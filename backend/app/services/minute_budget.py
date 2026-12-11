"""跨进程分钟额度：请求前持久预留，失败计入预算，GET 只检查不消耗。"""
import math
import re
import threading
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone

from .runtime_state import RuntimeStore, get_preferences, redact, utc_now
from .short_term_schedule import CONTINUOUS_ROUNDS, SH, next_slot, period_slots

try:
    import fcntl
except ImportError:
    fcntl = None

_locks = {}


class MinuteBudgetError(RuntimeError):
    pass


def stamp(value):
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if result.tzinfo is None:raise ValueError()
        return result.astimezone(timezone.utc)
    except (ValueError, TypeError, AttributeError):
        raise MinuteBudgetError('分钟额度记录的时间无法核验，已停止回源，请核对运行记录') from None


def quota_from_message(message):
    match = re.search(r'(\d+)\s*次\s*[/／每]\s*(小时|分钟|天)', message)
    return (int(match[1]), match[2]) if match and int(match[1]) > 0 else (None, None)


@contextmanager
def budget_lock(store):
    store.directory.mkdir(parents=True, exist_ok=True)
    with (store.directory/'minute-budget.lock').open('a+') as handle:
        lock = _locks.setdefault(str(store.directory.resolve()), threading.Lock())
        if fcntl:fcntl.flock(handle, fcntl.LOCK_EX)
        else:lock.acquire()
        try:yield
        finally:
            if fcntl:fcntl.flock(handle, fcntl.LOCK_UN)
            else:lock.release()


class MinuteBudget:
    def __init__(self, store=None, now=None, calendar=None):
        self.store, self.now = store or RuntimeStore(), (now or utc_now()).astimezone(timezone.utc)
        preferences = get_preferences(self.store)
        self.configured = preferences.minute_hourly_limit
        self.configured_daily = preferences.minute_daily_limit or None
        self.calendar = calendar

    @property
    def day(self):
        return self.now.astimezone(SH).date()

    def read(self):
        path = self.store.path('minute-budget')
        state = self.store.read('minute-budget')
        if state is None:
            if path.exists():raise MinuteBudgetError('分钟额度记录损坏或无法读取，已停止回源，请核对后恢复')
            return None
        if state.get('version') not in (1, 2) or not isinstance(state.get('attempts'), list):
            raise MinuteBudgetError('分钟额度记录格式异常，已停止回源')
        for item in state['attempts']:
            if stamp(item) > self.now+timedelta(seconds=2):raise MinuteBudgetError('分钟额度记录晚于当前时钟，已停止回源')
        return self.inherit_daily_quota(state)

    def inherit_daily_quota(self, state):
        if state.get('version') == 2:
            return state
        count, unit = quota_from_message(state.get('last_error') or '')
        if unit == '天' and state.get('last_error_at'):
            failed_at = stamp(state['last_error_at'])
            state['observed_daily_limit'] = count
            state['exhausted_on'] = str(failed_at.astimezone(SH).date())
            if state.get('retry_after') and stamp(state['retry_after']) == failed_at + timedelta(seconds=86405):
                state['retry_after'] = None
        state['version'] = 2
        return state

    def initial(self):
        state = {'version':2, 'configured_limit':self.configured, 'observed_limit':None, 'attempts':[],
                 'last_round_at':None, 'retry_after':None, 'last_error':'', 'last_error_at':None}
        legacy = self.store.read('short-term-intraday') or {}
        if legacy.get('phase') in ('trading','closing') and 'pool' in legacy:
            # 老进程的全部失败调用无法精确回填。等最后一次旧轮询满一小时再取数。
            try:deadline = stamp(legacy['checked_at'])+timedelta(seconds=3605)
            except (MinuteBudgetError,KeyError):deadline = self.now+timedelta(seconds=3605)
            if deadline > self.now:state['retry_after'] = deadline.isoformat()
            for error in legacy.get('errors', []):
                if 'rt_min' in str(error):
                    limit, unit = quota_from_message(str(error))
                    if unit == '小时':
                        state.update(observed_limit=limit, last_error=redact(error), last_error_at=legacy.get('checked_at'))
                    if unit == '天' and legacy.get('checked_at'):
                        state.update(observed_daily_limit=limit, last_error=redact(error), last_error_at=legacy['checked_at'],
                                     exhausted_on=str(stamp(legacy['checked_at']).astimezone(SH).date()))
        return state

    def initialize(self):
        with budget_lock(self.store):
            state = self.read()
            if state is None:
                state = self.initial();self.store.write('minute-budget', state)
            return state

    def policy(self, batches=1, state=None, *, scheduled=False):
        state = state if state is not None else (self.read() or self.initial())
        observed = state.get('observed_limit') if state.get('configured_limit') == self.configured else None
        observed_daily = state.get('observed_daily_limit')
        for saved_limit in (observed, observed_daily):
            if saved_limit is not None and (type(saved_limit) is not int or saved_limit < 1):
                raise MinuteBudgetError('分钟上游额度记录异常，已停止回源')
        limit = min(self.configured, observed) if observed else self.configured
        daily = min((cap for cap in (self.configured_daily, observed_daily) if cap is not None), default=None)
        required = 60*batches
        continuous = batches > 0 and limit >= required and (daily is None or daily >= CONTINUOUS_ROUNDS * batches)
        interval = 60 if continuous else math.ceil(3600*max(1,batches)/limit)+5
        timestamps = sorted(map(stamp, state['attempts']))
        attempts = [item for item in timestamps if item > self.now-timedelta(hours=1)]
        today_calls = sum(item.astimezone(SH).date() == self.day for item in timestamps)
        exhausted = state.get('exhausted_on') == str(self.day)
        daily_left = max(0, daily - today_calls) if daily is not None and not exhausted else 0 if exhausted else None
        next_at = self.now;blocked = ''
        if state.get('last_round_at') and (continuous or not scheduled):
            last = stamp(state['last_round_at'])
            if last > self.now+timedelta(seconds=2):raise MinuteBudgetError('分钟采样时钟回退，已停止回源')
            due=last.replace(second=0,microsecond=0)+timedelta(minutes=1) if continuous else last+timedelta(seconds=interval)
            if due>next_at:next_at=due;blocked='spacing'
        if len(attempts)+batches>limit and attempts:
            expires=attempts[min(len(attempts)-1,max(0,len(attempts)+batches-limit-1))]+timedelta(seconds=3605)
            if expires>next_at:next_at=expires;blocked='budget'
        if daily_left is not None and batches > daily_left:
            reset = datetime.combine(self.day + timedelta(days=1), time.min, tzinfo=SH).astimezone(timezone.utc)
            next_at=max(next_at,reset);blocked='daily_budget'
        if state.get('retry_after') and stamp(state['retry_after'])>next_at:
            next_at=stamp(state['retry_after']);blocked='cooldown'
        if batches>limit or (daily is not None and batches > daily):
            next_at=max(next_at,self.now+timedelta(hours=1));blocked='scope'
        bar_end = None
        calendar_pending = False
        slots = period_slots(batches, limit, daily) if not continuous else ()
        if scheduled and batches:
            if blocked == 'scope' or (not continuous and not slots):
                next_at, blocked = None, 'scope'
            else:
                from .etf_service import EtfService
                calendar = self.calendar or EtfService().cached_trade_dates
                previous_end = stamp(state['last_period_end']) if not continuous and state.get('last_period_end') else None
                bar_end, planned = next_slot(next_at, slots, previous_end, calendar, continuous=continuous)
                calendar_pending = planned is None
                if not blocked and (planned is None or planned > next_at):
                    blocked = 'calendar' if calendar_pending else 'window'
                next_at = planned
        reason = ('当前池内无待监测股票。' if not batches else
            f'本轮最多 {batches} 次请求；当前按 {limit} 次/小时控制。'+
            ('可逐分钟积累连续样本。' if continuous else '按计划读取已收完的 30 分钟行情，比较区间开盘与收盘。'))
        if blocked == 'cooldown':reason += ' 已进入跨进程退避，冷却前不再请求上游。'
        if blocked == 'daily_budget':reason += ' 今日剩余额度不足，等待下一交易日的计划窗口。'
        if blocked == 'scope':reason += ' 当前监测范围无法在额度内完成一轮，请核对监测上限和已确认额度。'
        return {'mode':'idle' if not batches else 'continuous' if continuous else 'low_frequency',
            'configured_hourly_limit':self.configured,'observed_hourly_limit':observed,'hourly_limit':limit,
            'batch_calls':batches,'required_hourly_calls':required,'continuous_rules_available':continuous,
            'sampling_interval_seconds':interval,'reserved_last_hour':len(attempts),
            'daily_limit':daily,'observed_daily_limit':observed_daily,'provider_daily_exhausted':exhausted,
            'reserved_today':today_calls,'remaining_today':daily_left,
            'period_minutes':1 if continuous else 30, 'period_end':bar_end.isoformat() if bar_end else None,
            'planned_times':[slot.strftime('%H:%M') for slot in slots],'last_success':state.get('last_success'),
            'next_request_at':next_at.isoformat() if next_at is not None and next_at>self.now else None,
            'calendar_pending':calendar_pending,
            'blocked':blocked,'allowed':batches>0 and next_at is not None and next_at<=self.now and batches<=limit
            and (not scheduled or continuous or bar_end is not None),
            'last_error':state.get('last_error',''),'last_error_at':state.get('last_error_at'), 'message':reason}

    def reserve(self, batches, *, scheduled=False):
        with budget_lock(self.store):
            state = self.read() or self.initial()
            policy = self.policy(batches,state,scheduled=scheduled)
            if not policy['allowed']:
                self.store.write('minute-budget',state)
                return policy
            if state.get('configured_limit') != self.configured:
                state['configured_limit'] = self.configured;state['observed_limit'] = None
            state['attempts'] = [item for item in state['attempts'] if
                                 stamp(item).astimezone(SH).date() == self.day or stamp(item)>self.now-timedelta(hours=1)]
            state['attempts'] += [self.now.isoformat()]*batches
            state['last_round_at'] = self.now.isoformat()
            if policy['period_end']:
                state['last_period_end'] = policy['period_end']
            # 持久化先于网络调用。中途失败未调用的预留也不退还，避免崩溃后超额。
            self.store.write('minute-budget',state)
            left = policy['remaining_today']
            return {**policy,'reserved_last_hour':policy['reserved_last_hour']+batches,
                    'reserved_today':policy['reserved_today']+batches,
                    'remaining_today':None if left is None else left-batches}

    def failure(self, error):
        message = redact(str(error));limit, unit = quota_from_message(message)
        limited = getattr(error,'kind',None)=='rate_limit' or unit is not None
        with budget_lock(self.store):
            state = self.read() or self.initial()
            state.update(last_error=message,last_error_at=self.now.isoformat())
            if unit == '天':
                state.update(observed_daily_limit=limit, exhausted_on=str(self.day))
            else:
                if unit == '小时':
                    state['observed_limit'] = limit
                delay = (65 if unit == '分钟' else 3605) if limited or getattr(error,'kind',None) in ('permission','auth') else get_preferences(self.store).retry_cooldown
                current = stamp(state['retry_after']) if state.get('retry_after') else self.now
                state['retry_after'] = max(current,self.now+timedelta(seconds=delay)).isoformat()
            self.store.write('minute-budget',state)
        return limited

    def success(self, latest, fresh, period, *, complete):
        with budget_lock(self.store):
            state = self.read()
            if state:
                state['last_success'] = {'checked_at':self.now.isoformat(),
                    'bar_time':latest.replace(tzinfo=timezone.utc).isoformat(), 'fresh':fresh, 'period_minutes':period}
                if complete:
                    state.update(last_error='', last_error_at=None)
                self.store.write('minute-budget',state)


def capability(session, store=None, now=None):
    from .short_term import SH, pool, preferences
    now=now or utc_now();store=store or RuntimeStore();config=preferences(store)
    codes,_,_=pool(session,now.astimezone(SH).date(),config,now)
    batches=math.ceil(min(len(codes),config.max_stocks)/50)
    try:return {**MinuteBudget(store,now).policy(batches,scheduled=True),'enabled':config.enabled,'pool':len(codes)}
    except MinuteBudgetError as error:
        return {'mode':'unknown','enabled':config.enabled,'pool':len(codes),'continuous_rules_available':False,
                'allowed':False,'message':str(error),'last_error':str(error)}

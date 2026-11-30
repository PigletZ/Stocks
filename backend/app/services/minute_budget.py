"""跨进程分钟额度：请求前持久预留，失败计入预算，GET 只检查不消耗。"""
import math
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from .runtime_state import RuntimeStore, get_preferences, redact, utc_now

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
    if not match:return None, 3605
    count = int(match[1]);unit = match[2]
    return (count if unit == '小时' else None), {'小时':3605, '分钟':65, '天':86405}[unit]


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
    def __init__(self, store=None, now=None):
        self.store, self.now = store or RuntimeStore(), (now or utc_now()).astimezone(timezone.utc)
        self.configured = get_preferences(self.store).minute_hourly_limit

    def read(self):
        path = self.store.path('minute-budget')
        state = self.store.read('minute-budget')
        if state is None:
            if path.exists():raise MinuteBudgetError('分钟额度记录损坏或无法读取，已停止回源，请核对后恢复')
            return None
        if state.get('version') != 1 or not isinstance(state.get('attempts'), list):
            raise MinuteBudgetError('分钟额度记录格式异常，已停止回源')
        for item in state['attempts']:
            if stamp(item) > self.now+timedelta(seconds=2):raise MinuteBudgetError('分钟额度记录晚于当前时钟，已停止回源')
        return state

    def initial(self):
        state = {'version':1, 'configured_limit':self.configured, 'observed_limit':None, 'attempts':[],
                 'last_round_at':None, 'retry_after':None, 'last_error':'', 'last_error_at':None}
        legacy = self.store.read('short-term-intraday') or {}
        if legacy.get('phase') in ('trading','closing') and 'pool' in legacy:
            # 老进程的全部失败调用无法精确回填。等最后一次旧轮询满一小时再取数。
            try:deadline = stamp(legacy['checked_at'])+timedelta(seconds=3605)
            except (MinuteBudgetError,KeyError):deadline = self.now+timedelta(seconds=3605)
            if deadline > self.now:state['retry_after'] = deadline.isoformat()
            for error in legacy.get('errors', []):
                if 'rt_min' in str(error):
                    limit, _ = quota_from_message(str(error))
                    if limit:
                        state.update(observed_limit=limit, last_error=redact(error), last_error_at=legacy.get('checked_at'))
        return state

    def initialize(self):
        with budget_lock(self.store):
            state = self.read()
            if state is None:
                state = self.initial();self.store.write('minute-budget', state)
            return state

    def policy(self, batches=1, state=None):
        state = state if state is not None else (self.read() or self.initial())
        observed = state.get('observed_limit') if state.get('configured_limit') == self.configured else None
        if observed is not None and (not isinstance(observed,int) or observed < 1):
            raise MinuteBudgetError('分钟上游额度记录异常，已停止回源')
        limit = min(self.configured, observed) if observed else self.configured
        required = 60*batches
        continuous = batches > 0 and limit >= required
        interval = 60 if continuous else math.ceil(3600*max(1,batches)/limit)+5
        attempts = sorted(stamp(item) for item in state['attempts'] if stamp(item) > self.now-timedelta(hours=1))
        next_at = self.now;blocked = ''
        if state.get('last_round_at'):
            last = stamp(state['last_round_at'])
            if last > self.now+timedelta(seconds=2):raise MinuteBudgetError('分钟采样时钟回退，已停止回源')
            due=last.replace(second=0,microsecond=0)+timedelta(minutes=1) if continuous else last+timedelta(seconds=interval)
            if due>next_at:next_at=due;blocked='spacing'
        if len(attempts)+batches>limit and attempts:
            expires=attempts[min(len(attempts)-1,max(0,len(attempts)+batches-limit-1))]+timedelta(seconds=3605)
            if expires>next_at:next_at=expires;blocked='budget'
        if state.get('retry_after') and stamp(state['retry_after'])>next_at:
            next_at=stamp(state['retry_after']);blocked='cooldown'
        if batches>limit:
            next_at=max(next_at,self.now+timedelta(hours=1));blocked='scope'
        reason = ('当前池内无待监测股票。' if not batches else
            f'本轮最多 {batches} 次请求；当前按 {limit} 次/小时控制。'+
            ('可逐分钟积累连续样本。' if continuous else f'仅低频采样，间隔至少 {interval} 秒；连续5分钟涨跌和20分钟放量规则不可用。'))
        if blocked == 'cooldown':reason += ' 已进入跨进程退避，冷却前不再请求上游。'
        if blocked == 'scope':reason += ' 本轮所需请求超过小时额度，请减小监测上限或核对已确认额度。'
        return {'mode':'idle' if not batches else 'continuous' if continuous else 'low_frequency',
            'configured_hourly_limit':self.configured,'observed_hourly_limit':observed,'hourly_limit':limit,
            'batch_calls':batches,'required_hourly_calls':required,'continuous_rules_available':continuous,
            'sampling_interval_seconds':interval,'reserved_last_hour':len(attempts),
            'next_request_at':next_at.isoformat() if next_at>self.now else None,
            'blocked':blocked,'allowed':batches>0 and next_at<=self.now and batches<=limit,
            'last_error':state.get('last_error',''),'last_error_at':state.get('last_error_at'), 'message':reason}

    def reserve(self, batches):
        with budget_lock(self.store):
            state = self.read() or self.initial()
            policy = self.policy(batches,state)
            if not policy['allowed']:
                self.store.write('minute-budget',state)
                return policy
            if state.get('configured_limit') != self.configured:
                state['configured_limit'] = self.configured;state['observed_limit'] = None
            state['attempts'] = [item for item in state['attempts'] if stamp(item)>self.now-timedelta(hours=1)]
            state['attempts'] += [self.now.isoformat()]*batches
            state['last_round_at'] = self.now.isoformat()
            # 持久化先于网络调用。中途失败未调用的预留也不退还，避免崩溃后超额。
            self.store.write('minute-budget',state)
            return {**policy,'reserved_last_hour':len(state['attempts'])}

    def failure(self, error):
        message = redact(str(error));limit, seconds = quota_from_message(message)
        limited = getattr(error,'kind',None)=='rate_limit' or limit is not None
        with budget_lock(self.store):
            state = self.read() or self.initial()
            state.update(last_error=message,last_error_at=self.now.isoformat())
            if limit:state['observed_limit'] = limit
            delay = seconds if limited else 3605 if getattr(error,'kind',None) in ('permission','auth') else get_preferences(self.store).retry_cooldown
            current = stamp(state['retry_after']) if state.get('retry_after') else self.now
            state['retry_after'] = max(current,self.now+timedelta(seconds=delay)).isoformat()
            self.store.write('minute-budget',state)
        return limited

    def success(self):
        with budget_lock(self.store):
            state = self.read()
            if state:
                state['last_error']='';state['last_error_at']=None;self.store.write('minute-budget',state)


def capability(session, store=None, now=None):
    from .short_term import SH, pool, preferences
    now=now or utc_now();store=store or RuntimeStore();config=preferences(store)
    codes,_,_=pool(session,now.astimezone(SH).date(),config,now)
    batches=math.ceil(min(len(codes),config.max_stocks)/50)
    try:return {**MinuteBudget(store,now).policy(batches),'enabled':config.enabled,'pool':len(codes)}
    except MinuteBudgetError as error:
        return {'mode':'unknown','enabled':config.enabled,'pool':len(codes),'continuous_rules_available':False,
                'allowed':False,'message':str(error),'last_error':str(error)}

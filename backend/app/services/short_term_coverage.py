"""Local sampling receipts and independent monitoring of missed trading windows."""
import json
from datetime import datetime, time, timedelta, timezone

from sqlalchemy.dialects.sqlite import insert
from sqlmodel import select

from ..models import ShortTermEvent, ShortTermSamplingRound
from .minute_budget import capability
from .runtime_state import RuntimeStore, utc_now
from .short_term import candidate, iso, minute_phase
from .short_term_schedule import MINUTE_RUNS, SH


WATCHDOG = 'short-term-watchdog'
KIND = 'intraday_coverage'
REASONS = {
    'provider_quota': '上游已报告当日分钟额度耗尽，当前取数已暂停。',
    'local_quota': '本地额度不足以完成本轮取数。',
    'source_limit': '本轮受到上游频率限制或仍在退避。',
    'source_error': '分钟行情请求失败，详见盘中监测状态。',
    'empty': '已执行采样，未取得当期闭合行情。',
    'missed': '已过计划取数窗口，未收到采样任务的执行记录。',
    'budget_unknown': '分钟额度记录待核验，取数已暂停。',
    'scope': '当前监测范围超出单轮可用分钟额度。',
}


def save_round(session, window, period, checked_at, status, expected, received=0, *, attempted=True):
    statement = insert(ShortTermSamplingRound).values(
        window_at=window, period_minutes=period, checked_at=checked_at.astimezone(timezone.utc).replace(tzinfo=None),
        status=status if attempted else f'blocked_{status}', expected=expected, received=received,
    )
    keys = ['window_at', 'period_minutes']
    if attempted:
        session.exec(statement.on_conflict_do_update(index_elements=keys, set_={
            field: getattr(statement.excluded, field) for field in ('checked_at', 'status', 'expected', 'received')}))
    else:
        session.exec(statement.on_conflict_do_nothing(index_elements=keys))


def planned_windows(day, period, clocks):
    def instant(clock):
        return datetime.combine(day, clock, tzinfo=SH).astimezone(timezone.utc).replace(tzinfo=None)

    if period == 30:
        return [instant(time.fromisoformat(clock)) for clock in clocks]
    return [instant(start) + timedelta(minutes=offset) for start, end in MINUTE_RUNS
            for offset in range((instant(end) - instant(start)) // timedelta(minutes=1))]


def blocked_round(session, now, decision, size):
    reason = {'daily_budget': 'provider_quota' if decision['provider_daily_exhausted'] else 'local_quota',
              'budget': 'local_quota', 'cooldown': 'source_limit', 'scope': 'scope'}.get(decision['blocked'])
    if reason is None:
        return
    period = decision['period_minutes']
    current = now.astimezone(timezone.utc).replace(tzinfo=None, second=0, microsecond=0)
    window = current - timedelta(minutes=1) if period == 30 else current
    if window in planned_windows(now.astimezone(SH).date(), period, decision['planned_times']):
        save_round(session, window, period, now, reason, size, attempted=False)
        session.commit()


def utc_naive(value):
    try:
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is not None:
            return timestamp.astimezone(timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError):
        pass
    return None


def sampling_status(session, day, now, phase, policy, tracking):
    period = policy.get('period_minutes', 30)
    current = now.astimezone(timezone.utc).replace(tzinfo=None)
    started = utc_naive(tracking.get('started_at'))
    checked = utc_naive(tracking.get('checked_at'))
    response = {'period_minutes': period, 'watchdog_checked_at': iso(checked), 'state': 'pending', 'reason': None,
                'planned': 0, 'complete': 0, 'partial': 0, 'missed': 0, 'failed': 0, 'not_requested': 0,
                'last_window_at': None, 'rounds': []}
    if phase == 'unknown' or phase == 'holiday' or not policy['enabled'] or policy['mode'] == 'idle':
        response['state'] = 'calendar_unknown' if phase == 'unknown' else 'holiday' if phase == 'holiday' else 'disabled' if not policy['enabled'] else 'idle'
        return response
    windows = planned_windows(day, period, policy.get('planned_times', []))
    if not windows:
        if phase in ('trading', 'closing'):
            reason = 'budget_unknown' if policy['mode'] == 'unknown' else 'scope'
            response.update(state='interrupted', reason=reason, last_window_at=iso(current))
        return response
    start = datetime.combine(day, time.min) - timedelta(hours=8)
    records = {row.window_at: row for row in session.exec(select(ShortTermSamplingRound).where(
        ShortTermSamplingRound.period_minutes == period, ShortTermSamplingRound.window_at >= start,
        ShortTermSamplingRound.window_at <= current))}
    error_at = utc_naive(policy.get('last_error_at'))
    quota_at = error_at if policy.get('provider_daily_exhausted') else None
    rounds = []
    for window in sorted(set(windows) | records.keys()):
        row = records.get(window)
        dispatch = window + timedelta(minutes=1 if period == 30 else 0)
        attempted = None
        if row:
            status = row.status
            if status.startswith('blocked_'):
                status, attempted = status.removeprefix('blocked_'), False
            elif status in ('complete', 'partial', 'source_error', 'empty'):
                attempted = True
            elif status in ('local_quota', 'scope'):
                attempted = False
            elif status == 'provider_quota' and quota_at is not None:
                attempted = row.checked_at == quota_at
            elif status == 'source_limit' and row.checked_at == error_at:
                attempted = True
        elif current < dispatch + timedelta(minutes=4 if period == 30 else 3):
            status = 'paused' if quota_at is not None and quota_at < dispatch else 'pending'
        elif quota_at is not None and quota_at < dispatch + timedelta(minutes=1):
            status, attempted = 'provider_quota', quota_at >= dispatch
        elif started is None or dispatch < started:
            status = 'unverified'
        else:
            status = 'missed'
        rounds.append({'window_at': iso(window), 'status': status, 'checked_at': iso(row.checked_at) if row else None,
                       'expected': row.expected if row else None, 'received': row.received if row else None,
                       'attempted': attempted})
    observed = [row for row in rounds if row['status'] not in ('pending', 'paused', 'unverified')]
    if observed:
        last = observed[-1]
        status = last['status']
        response['last_window_at'] = last['window_at']
        if status in ('complete', 'partial'):
            response['state'] = 'healthy' if status == 'complete' else 'partial'
        elif status != 'missed' or period == 30 or (
            len(observed) >= 5 and all(row['status'] == 'missed' for row in observed[-5:])
            and utc_naive(last['window_at']) - utc_naive(observed[-5]['window_at']) == timedelta(minutes=4)
        ):
            response.update(state='interrupted', reason=status)
    if quota_at is not None and quota_at <= current:
        response.update(state='interrupted', reason='provider_quota', last_window_at=iso(quota_at))
    response.update(planned=len(windows), complete=sum(row['status'] == 'complete' for row in rounds),
                    partial=sum(row['status'] == 'partial' for row in rounds),
                    missed=sum(row['status'] == 'missed' for row in rounds),
                    failed=sum(row['status'] in REASONS and row['attempted'] is True for row in rounds),
                    not_requested=sum(row['attempted'] is False for row in rounds),
                    rounds=rounds if period == 30 else [])
    return response


def record_incident(session, day, now, report):
    state = report['state']
    if state not in ('interrupted', 'healthy'):
        return False
    latest = session.exec(select(ShortTermEvent).where(ShortTermEvent.mode == 'monitor', ShortTermEvent.kind == KIND)
                          .order_by(ShortTermEvent.id.desc()).limit(1)).first()
    active = state == 'interrupted'
    if active == bool(latest and latest.active):
        return False
    window = report['last_window_at']
    if not active and utc_naive(window) < utc_naive(json.loads(latest.snapshot_json)['window_at']):
        return False
    reason = report['reason']
    title = '盘中异动监测中断' if active else '盘中异动监测已恢复'
    rule = REASONS[reason] if active else '已取得一轮完整闭合行情，新的采样已恢复。'
    snapshot = candidate(day, 'monitor', KIND, 'intraday', title, 2,
                         '', '', rule, window, category='system', unit='')['snapshot']
    snapshot.update(source='盘中采样记录与分钟额度', scope_note='核对计划轮次、采样结果及本地额度记录。',
                    window_at=window, coverage_reason=reason)
    detected = now.astimezone(timezone.utc).replace(tzinfo=None)
    cycle = (latest.cycle + int(active)) if latest else 1
    session.add(ShortTermEvent(event_key=f'monitor:{KIND}:{cycle}', business_date=day, mode='monitor', category='system',
        subject='intraday', kind=KIND, title=title, level=2, cycle=cycle, active=active,
        notify_after=detected, detected_at=detected, snapshot_json=json.dumps(snapshot, ensure_ascii=False)))
    session.commit()
    return True


def check_sampling(session, store=None, now=None, etf=None):
    store, now = store or RuntimeStore(), now or utc_now()
    day = now.astimezone(SH).date()
    phase, _ = minute_phase(etf, now)
    tracking = store.read(WATCHDOG) or {}
    if utc_naive(tracking.get('started_at')) is None:
        tracking['started_at'] = now.isoformat()
    report = sampling_status(session, day, now, phase, capability(session, store, now), tracking)
    record_incident(session, day, now, report)
    store.write(WATCHDOG, {**tracking, 'checked_at': now.isoformat()})
    return report

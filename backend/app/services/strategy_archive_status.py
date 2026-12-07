"""Track missing closing rankings and route last-attempt failures to the inbox."""
from datetime import time, timedelta

from sqlalchemy import func
from sqlmodel import select

from ..models import StrategyShortArchiveRun, StrategyShortSnapshot
from .holding_scope import SH, utc
from .short_term import candidate, current_events, persist


FIRST_ATTEMPT = time(17, 30)
LAST_ATTEMPT = time(22, 15)
LOOKBACK = 30
STATUS_TEXT = {
    'calendar_missing': '官方交易日历尚未确认',
    'quotes_missing': '收盘报价尚未齐备',
    'history_missing': '复权因子或历史行情覆盖不足',
    'window_missing': '历史交易日覆盖不足',
    'coverage': '收盘报价或复权覆盖不足',
    'error': '归档任务执行异常，请核对任务日志',
}


def record_attempt(session, day, instant, state, note):
    row = session.get(StrategyShortArchiveRun, day)
    if row is None:
        row = StrategyShortArchiveRun(trade_date=day, checked_at=instant.replace(tzinfo=None), state=state, note=note)
    row.checked_at = instant.replace(tzinfo=None)
    row.state = state
    row.note = note
    session.add(row)
    if state in ('missing', 'frozen'):
        item = candidate(day, 'strategy', 'short_archive_gap', 'short-archive', f'{day} 短线榜缺档',
                         1, '', '', note, instant.isoformat(), category='market', triggered=state == 'missing', unit='')
        previous = next((row for row in current_events(session, day, 'strategy') if row.event_key == item['key']), None)
        if (previous is None and state == 'missing') or (previous and previous.active and state == 'frozen'):
            persist(session, [item], instant, commit=False)
    session.commit()


def record_unsaved(session, day, instant, status):
    local = utc(instant).astimezone(SH)
    if status == 'non_trading_day':
        record_attempt(session, day, instant, 'closed', '休市')
    elif local.time() >= FIRST_ATTEMPT:
        state = 'missing' if local.time() >= LAST_ATTEMPT else 'retry'
        record_attempt(session, day, instant, state, STATUS_TEXT.get(status, STATUS_TEXT['coverage']))


def archive_calendar(session, day, now, calendar):
    start = day - timedelta(days=LOOKBACK - 1)
    runs = {row.trade_date: row for row in session.exec(select(StrategyShortArchiveRun).where(
        StrategyShortArchiveRun.trade_date.between(start, day)))}
    archives = dict(session.exec(select(StrategyShortSnapshot.trade_date, StrategyShortSnapshot.captured_at).where(
        StrategyShortSnapshot.trade_date.between(start, day))).all())
    activated = first_observed(session)
    if activated and day < activated:
        return []
    first = max(start, activated) if activated else day
    cached = calendar(first, day)
    sessions = set(cached[0]) if cached else None
    result = []
    for offset in range((day - first).days + 1):
        current = day - timedelta(days=offset)
        run = runs.get(current)
        checked = utc(run.checked_at).isoformat() if run else None
        if current in archives:
            state, note, checked = 'frozen', '已保存正式榜', utc(archives[current]).isoformat()
        elif run:
            state, note = run.state, run.note
            if state == 'retry' and (current < now.date() or now.time() >= LAST_ATTEMPT):
                state = 'missing'
        elif sessions is None:
            state, note = 'unknown', '官方交易日历尚未确认'
        elif current not in sessions:
            state, note = 'closed', '休市'
        elif current == now.date() and now.time() < LAST_ATTEMPT:
            state, note = 'pending', '等待当日盘后归档'
        else:
            state, note = 'missing', '该日无归档或任务记录'
        result.append({'date': str(current), 'state': state, 'note': note, 'checked_at': checked})
    return result


def first_observed(session):
    dates = [session.exec(select(func.min(model.trade_date))).one()
             for model in (StrategyShortArchiveRun, StrategyShortSnapshot)]
    return min((day for day in dates if day is not None), default=None)


def reconcile_recent(session, day, instant, calendar):
    first = first_observed(session)
    previous = day - timedelta(days=1)
    if not first or first > previous:
        return
    cached = calendar(max(first, day - timedelta(days=7)), previous)
    if cached is None:
        return
    for missing in sorted(set(cached[0])):
        if session.get(StrategyShortSnapshot, missing) is not None:
            continue
        run = session.get(StrategyShortArchiveRun, missing)
        if run and run.state in ('closed', 'missing'):
            continue
        record_attempt(session, missing, instant, 'missing', run.note if run else '该日无归档或任务记录')

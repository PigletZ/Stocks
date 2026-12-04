"""Archive complete same-day short strategy rankings for forward evaluation."""
import json
from collections import defaultdict
from datetime import timedelta
from statistics import mean

from sqlalchemy.dialects.sqlite import insert
from sqlmodel import select

from ..models import IndexDaily, StrategyShortSnapshot
from .etf_service import EtfService
from .holding_scope import SH, utc
from .job_monitor import record_progress, tracked_job
from .price_basis import positive_decimal
from .runtime_state import utc_now
from .strategy_discovery import _history, discover
from .strategy_execution import HORIZON, ROUND_TRIP_COST_PCT, adjusted_close, execution_path, opening_data
from .strategy_index_confirmation import INDEX_BY_MARKET


MAX_DAYS = 30
COHORTS = ('top5', 'top10', 'all', 'index_aligned', 'index_inactive', 'index_unknown',
           'peer_confirmed', 'peer_unconfirmed', 'peer_unknown')
MISSING = (None, None, None)


@tracked_job('strategy-short-snapshot')
def archive_short_list(session, now=None, calendar=None):
    instant = utc(now or utc_now())
    current = instant.astimezone(SH)
    day = current.date()
    if session.get(StrategyShortSnapshot, day) is not None:
        record_progress(skipped=1, confirmed_skip=True, message='已冻结当日首次完整短线榜')
        return False
    result = discover(session, day, now=instant, calendar=calendar, capture=True)
    if result['status'] == 'non_trading_day':
        record_progress(skipped=1, confirmed_skip=True, message='休市日')
        return False
    coverage = result['coverage']
    if (result['status'] != 'ready' or not coverage or not coverage['universe']
            or coverage['quoted'] < .90 * coverage['universe'] or coverage['evaluated'] < .85 * coverage['liquid']):
        record_progress(deferred=1, message=f'{day} 收盘报价或复权覆盖不足，等待下次重试')
        return False
    payload = {key: result[key] for key in (
        'date', 'status', 'total', 'counts', 'items', 'coverage', 'rules', 'rule_version', 'index_rules', 'peer_min_amount',
    )}
    for row in payload['items']:
        row.pop('watched', None)
    statement = insert(StrategyShortSnapshot).values(trade_date=day, captured_at=instant.replace(tzinfo=None),
                                                    payload_json=json.dumps(payload, ensure_ascii=False, allow_nan=False))
    session.exec(statement.on_conflict_do_nothing(index_elements=['trade_date']))
    session.commit()
    record_progress(succeeded=1, written_rows=result['total'], message=f'{day} 短线快照已冻结')
    return True


def memberships(row):
    groups = ['all']
    if row['rank'] <= 10:
        groups.append('top10')
    if row['rank'] <= 5:
        groups.append('top5')
    index = row['index_confirmation']['status']
    groups.append(f'index_{index}' if index in ('aligned', 'inactive') else 'index_unknown')
    peers = row['peer_evidence'] or []
    if any(peer['matches'] for peer in peers):
        groups.append('peer_confirmed')
    elif any(peer['pool'] for peer in peers) and all(peer['evaluated'] == peer['pool'] for peer in peers):
        groups.append('peer_unconfirmed')
    else:
        groups.append('peer_unknown')
    return groups


def summarize(samples):
    daily = defaultdict(list)
    counts = dict.fromkeys(('pending', 'unavailable', 'locked', 'exit_locked', 'simulated'), 0)
    drawdowns = []
    for day, state, excess, drawdown in samples:
        counts[state] += 1
        if state == 'simulated':
            daily[day].append(excess)
            drawdowns.append(drawdown)
    average = [mean(values) for values in daily.values()]
    return {**counts, 'total': len(samples), 'days': len(average),
            'net_excess_pct': mean(average) if average else None,
            'drawdown_pct': mean(drawdowns) if average else None,
            'better_days': sum(value > 0 for value in average)}


def archive_outcomes(session, as_of=None, now=None, calendar=None):
    local = utc(now or utc_now()).astimezone(SH)
    target = as_of or local.date()
    if target > local.date():
        raise ValueError('不能查看未来的策略效果')
    archives = list(reversed(session.exec(select(StrategyShortSnapshot).where(
        StrategyShortSnapshot.trade_date <= target).order_by(StrategyShortSnapshot.trade_date.desc()).limit(MAX_DAYS)).all()))
    signals = [(record.trade_date, json.loads(record.payload_json)['items']) for record in archives]
    result = {'archive_days': len(archives), 'from': str(signals[0][0]) if signals else None,
              'through': str(signals[-1][0]) if signals else None, 'as_of': str(target),
              'horizon': HORIZON, 'cost_pct': float(ROUND_TRIP_COST_PCT), 'groups': {}}
    if not signals:
        return result
    read_calendar = calendar or EtfService().cached_trade_dates
    cached = read_calendar(signals[0][0], target)
    days = sorted({day for day in cached[0] if day <= target and (day < local.date() or local.hour >= 15)}) if cached else []
    positions = {day: i for i, day in enumerate(days)}
    codes = {row['code'] for _, rows in signals for row in rows}
    ranges = {day: days[positions[day]:positions[day] + HORIZON + 1] for day, _ in signals if day in positions}
    needed = sorted({d for window in ranges.values() if len(window) > HORIZON for d in window})
    index_codes = tuple(INDEX_BY_MARKET.values())
    quotes = _history(session, codes, needed) if needed else {}
    bars, index_open = opening_data(session, codes, needed, index_codes) if needed else ({}, {})
    index_close = {(code, day): positive_decimal(close) for code, day, close in session.exec(select(
        IndexDaily.code, IndexDaily.trade_date, IndexDaily.close,
    ).where(IndexDaily.code.in_(index_codes), IndexDaily.trade_date.in_(needed)))} if needed else {}
    cohorts = defaultdict(list)
    for day, rows in signals:
        window = ranges.get(day)
        for row in rows:
            code = row['code']
            index = row['index_confirmation']['code']
            if window is None:
                outcome = ('unavailable', None, None)
            elif len(window) <= HORIZON:
                outcome = ('pending', None, None)
            else:
                history = quotes.get(code, {})
                entry, exit_day = window[1], window[-1]
                outcome = execution_path(bars.get((code, entry)), bars.get((code, exit_day)),
                                         [history.get(d, MISSING) for d in window[1:]],
                                         adjusted_close(history.get(day, MISSING)),
                                         index_open.get((index, entry)), index_close.get((index, exit_day)))
            for group in memberships(row):
                cohorts[group].append((day, *outcome))
    result['groups'] = {group: summarize(cohorts[group]) for group in COHORTS}
    return result

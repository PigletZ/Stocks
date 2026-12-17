"""Archive complete same-day short strategy rankings for forward evaluation."""
import json
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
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
from .strategy_archive_status import archive_calendar, reconcile_recent, record_attempt, record_unsaved
from .strategy_execution import HORIZON, ROUND_TRIP_COST_PCT, adjusted_close, execution_path, opening_data
from .strategy_index_confirmation import INDEX_BY_MARKET, review_indices
from .strategy_portfolio_ledger import read_portfolio
from .strategy_price_limits import daily_limits
from .strategy_health import rolling
from ..models import MarketDailyStat


MAX_DAYS = 30
COHORTS = ('top5', 'top10', 'rank6_10', 'after10', 'all', 'index_aligned', 'index_inactive', 'index_unknown',
           'peer_confirmed', 'peer_unconfirmed', 'peer_unknown')
MISSING = (None, None, None)
COST_SCENARIOS = (('low', Decimal('.15'), Decimal(0)), ('base', ROUND_TRIP_COST_PCT, Decimal(0)),
                  ('stress', Decimal('.45'), Decimal('.1')))


@tracked_job('strategy-short-snapshot')
def archive_short_list(session, now=None, calendar=None):
    instant = utc(now or utc_now())
    current = instant.astimezone(SH)
    day = current.date()
    reconcile_recent(session, day, instant, calendar or EtfService().cached_trade_dates)
    if session.get(StrategyShortSnapshot, day) is not None:
        record_progress(skipped=1, confirmed_skip=True, message='已冻结当日首次完整短线榜')
        return False
    try:
        result = discover(session, day, now=instant, calendar=calendar, capture=True)
    except Exception:
        session.rollback()
        record_unsaved(session, day, instant, 'error')
        raise
    if result['status'] == 'non_trading_day':
        record_unsaved(session, day, instant, result['status'])
        record_progress(skipped=1, confirmed_skip=True, message='休市日')
        return False
    coverage = result['coverage']
    if (result['status'] != 'ready' or not coverage or not coverage['universe']
            or coverage['quoted'] < .90 * coverage['universe'] or coverage['evaluated'] < .85 * coverage['liquid']):
        record_unsaved(session, day, instant, result['status'])
        record_progress(deferred=1, message=f'{day} 收盘报价或复权覆盖不足，等待下次重试')
        return False
    # 17:30 may precede the 18:30 index catch-up. Retry at 20:30 with a fallback
    # for persistent upstream gaps. Never touch a previously published ranking.
    if current.hour < 19 and any(r['index_confirmation']['status'] == 'unknown' for r in result['items']):
        record_attempt(session, day, instant, 'retry', '等待同日指数补齐，晚间重试')
        record_progress(deferred=1, message='收盘指数未齐，等待晚间重试')
        return False
    payload = {key: result[key] for key in (
        'date', 'status', 'total', 'counts', 'items', 'coverage', 'rules', 'rule_version', 'index_rules', 'peer_min_amount',
    )}
    for row in payload['items']:
        row.pop('watched', None)
    statement = insert(StrategyShortSnapshot).values(trade_date=day, captured_at=instant.replace(tzinfo=None),
                                                    payload_json=json.dumps(payload, ensure_ascii=False, allow_nan=False))
    session.exec(statement.on_conflict_do_nothing(index_elements=['trade_date']))
    record_attempt(session, day, instant, 'frozen', '已保存正式榜')
    record_progress(succeeded=1, written_rows=result['total'], message=f'{day} 短线快照已冻结')
    return True


def memberships(row):
    groups = ['all']
    if row['rank'] <= 10:
        groups.append('top10')
    if row['rank'] <= 5:
        groups.append('top5')
    elif row['rank'] <= 10:
        groups.append('rank6_10')
    else:
        groups.append('after10')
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


def same_day_comparison(left, right, name):
    series = []
    for group in (left, right):
        daily = defaultdict(list)
        for day, state, excess, _ in group:
            if state == 'simulated':
                daily[day].append(excess)
        series.append(daily)
    a, b = series
    common = sorted(a.keys() & b.keys())
    return {'against': name, 'days': len(common),
            'difference_pct': mean(mean(a[day]) - mean(b[day]) for day in common) if common else None}


def archive_outcomes(session, as_of=None, now=None, calendar=None):
    local = utc(now or utc_now()).astimezone(SH)
    target = as_of or local.date()
    if target > local.date():
        raise ValueError('不能查看未来的策略效果')
    archives = list(reversed(session.exec(select(StrategyShortSnapshot).where(
        StrategyShortSnapshot.trade_date <= target).order_by(StrategyShortSnapshot.trade_date.desc()).limit(MAX_DAYS)).all()))
    payloads = {r.trade_date: json.loads(r.payload_json) for r in archives}
    signals = [(day, data['items']) for day, data in payloads.items()]
    read_calendar = calendar or EtfService().cached_trade_dates
    result = {'archive_days': len(archives), 'from': str(signals[0][0]) if signals else None,
              'through': str(signals[-1][0]) if signals else None, 'as_of': str(target),
              'horizon': HORIZON, 'cost_pct': float(ROUND_TRIP_COST_PCT), 'groups': {},
              'calendar': archive_calendar(session, target, local, read_calendar), 'portfolio': read_portfolio(session, target, MAX_DAYS),
              'comparisons': [], 'scenarios': [], 'limit_coverage': {'known': 0, 'attempted': 0}}
    if not signals:
        return result
    cached = read_calendar(signals[0][0], target)
    days = sorted({day for day in cached[0] if day <= target and (day < local.date() or local.hour >= 15)}) if cached else []
    positions = {day: i for i, day in enumerate(days)}
    codes = {row['code'] for _, rows in signals for row in rows}
    ranges = {day: days[positions[day]:positions[day] + HORIZON + 1] for day, _ in signals if day in positions}
    needed = days
    index_codes = tuple(INDEX_BY_MARKET.values())
    quotes = _history(session, codes, needed) if needed else {}
    bars, index_open = opening_data(session, codes, needed, index_codes) if needed else ({}, {})
    limits = daily_limits(session, needed)
    index_close = {(code, day): positive_decimal(close) for code, day, close in session.exec(select(
        IndexDaily.code, IndexDaily.trade_date, IndexDaily.close,
    ).where(IndexDaily.code.in_(index_codes), IndexDaily.trade_date.in_(needed)))} if needed else {}
    cohorts = defaultdict(list)
    checked = defaultdict(list)
    partitions = defaultdict(list)
    markets = {m.stat_date: m for m in session.exec(select(MarketDailyStat).where(
        MarketDailyStat.stat_date.in_(list(payloads))))}
    scenarios = defaultdict(list)
    for day, rows in signals:
        review_indices(session, day, rows, read_calendar, payloads[day].get('index_rules'))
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
                arguments = (bars.get((code, entry)), bars.get((code, exit_day)),
                             [history.get(d, MISSING) for d in window[1:]], adjusted_close(history.get(day, MISSING)),
                             index_open.get((index, entry)), index_close.get((index, exit_day)))
                rules = {'entry_limit': limits.get((code, entry)), 'exit_limit': limits.get((code, exit_day))}
                result['limit_coverage']['attempted'] += 1
                result['limit_coverage']['known'] += int(bool(rules['entry_limit'] and rules['exit_limit']))
                outcome = execution_path(*arguments, **rules)
                if outcome[0] == 'simulated':
                    for name, fee, slippage in COST_SCENARIOS:
                        trade = outcome if name == 'base' else execution_path(
                            *arguments, **rules, cost_pct=fee, slippage_pct=slippage)
                        scenarios[name].append((day, *trade))
            evidence = row['index_confirmation']
            if row['rank'] <= 5:
                version = payloads[day].get('rule_version', 1)
                partitions['规则 v' + str(version)].append((day, *outcome))
                market = markets.get(day)
                if market and market.up + market.down:
                    label = '上涨家数占比不足四成' if market.up / (market.up + market.down) < .4 else '上涨家数占比至少四成'
                    partitions[label].append((day, *outcome))
            if evidence.get('rechecked'):
                checked[evidence['status']].append((day, *outcome))
                row = {**row, 'index_confirmation': evidence['original']}
            for group in memberships(row):
                cohorts[group].append((day, *outcome))
    result['rechecked'] = {key: summarize(samples) for key, samples in checked.items()}
    result['partitions'] = {key: summarize(samples) for key, samples in partitions.items()}
    result['rolling'] = rolling(session, signals[-1][0], read_calendar)
    result['groups'] = {group: summarize(cohorts[group]) for group in COHORTS}
    result['comparisons'] = [same_day_comparison(cohorts['top5'], cohorts[key], key) for key in ('rank6_10', 'after10')]
    result['scenarios'] = [{'id': name, 'fee_pct': float(fee), 'slippage_pct': float(slippage), **summarize(scenarios[name])}
                           for name, fee, slippage in COST_SCENARIOS]
    return result

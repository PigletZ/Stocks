"""比较相邻阈值，使用时间上后置的样本验证选中的调整。"""
from datetime import datetime, timedelta
from decimal import Decimal
from math import isfinite
from statistics import mean
from uuid import uuid4

from sqlalchemy import func
from sqlmodel import select

from ..models import IndexDaily, StockDailyQuote
from .etf_service import EtfService
from .holding_scope import SH, utc
from .job_monitor import tracked_job
from .price_basis import positive_decimal
from .runtime_state import RuntimeStore, utc_now
from .strategy_discovery import _checks, _history, _metrics, candidate_rank
from .strategy_execution import HORIZON, empty_execution, execution_path, opening_data, record_execution, summarize_execution
from .strategy_historical_universe import historical_universes, refresh_universes
from .strategy_index_confirmation import INDEX_BY_MARKET
from .strategy_price_limits import daily_limits, refresh_limits
from .strategy_rules import DEFAULT_RULES, TUNING, append_version, as_of, compile_rules, next_session, timeline, version_view


TRAIN_DAYS = 10
HOLDOUT_DAYS = 5
MIN_ADVANTAGE = 0.2
MAX_DRAWDOWN_DETERIORATION = .5
MAX_DATA_LAG = 3
STATE_KEY = 'strategy-calibration'


def adjacent_options(active):
    options = [active.copy()]
    for key, grid in TUNING.items():
        index = grid.index(active[key])
        for neighbor in (index - 1, index + 1):
            if 0 <= neighbor < len(grid):
                options.append({**active, key: grid[neighbor]})
    return options


def _daily():
    return {'picked': 0, 'observed': 0, 'sum_excess': 0.0, 'execution': empty_execution()}


def compare(days, index, need_days, need_samples, *, top5=False):
    pairs = []
    for day in days:
        baseline, challenger = day[0], day[index]
        if top5:
            baseline, challenger = baseline['top5'], challenger['top5']
        if all(row['picked'] and row['execution']['simulated'] >= 0.85 * row['picked'] for row in (baseline, challenger)):
            pairs.append((baseline['execution'], challenger['execution']))
    samples = [sum(pair[i]['simulated'] for pair in pairs) for i in (0, 1)]
    if (len(pairs) < need_days or min(samples) < need_samples
            or not 0.5 * samples[0] <= samples[1] <= 1.5 * samples[0]):
        return None
    means = [mean(pair[i]['open_sum'] / pair[i]['simulated'] for pair in pairs) for i in (0, 1)]
    drawdowns = [mean(pair[i]['drawdown_sum'] / pair[i]['simulated'] for pair in pairs) for i in (0, 1)]
    return {
        'days': len(pairs), 'baseline_samples': samples[0], 'challenger_samples': samples[1],
        'baseline_excess_pct': round(means[0], 4), 'challenger_excess_pct': round(means[1], 4),
        'improvement_pct': round(means[1] - means[0], 4),
        'better_days': sum(b['open_sum'] / b['simulated'] > a['open_sum'] / a['simulated'] for a, b in pairs),
        'baseline_drawdown_pct': round(drawdowns[0], 4), 'challenger_drawdown_pct': round(drawdowns[1], 4),
    }


def evaluate_options(training, holdout, options):
    """验证只看训练选中的一项，不从验证集再挑看起来最好的选项。"""
    trials = [{'parameters': option, 'training': compare(training, i, 7, 25),
               'training_top5': compare(training, i, 7, 15, top5=True)}
              for i, option in enumerate(options[1:], 1)]
    ranked = [(row['training']['improvement_pct'], i) for i, row in enumerate(trials, 1)
              if row['training'] and row['training']['improvement_pct'] >= MIN_ADVANTAGE
              and acceptable_front_ranks(row['training_top5'])
              and row['training']['challenger_drawdown_pct'] >= row['training']['baseline_drawdown_pct'] - MAX_DRAWDOWN_DETERIORATION]
    if not ranked:
        return None, trials, 'training_weak'
    _, index = max(ranked, key=lambda pair: pair[0])
    validation = compare(holdout, index, HOLDOUT_DAYS, 15)
    front_ranks = compare(holdout, index, HOLDOUT_DAYS, 15, top5=True)
    selected = {**trials[index - 1], 'validation': validation, 'validation_top5': front_ranks}
    if validation is None:
        return selected, trials, 'validation_missing'
    if validation['baseline_excess_pct'] <= 0 and validation['challenger_excess_pct'] <= 0:
        return selected, trials, 'observing_negative'
    if (validation['improvement_pct'] < MIN_ADVANTAGE or validation['better_days'] < 3
            or validation['challenger_excess_pct'] <= 0
            or validation['challenger_drawdown_pct'] < validation['baseline_drawdown_pct'] - MAX_DRAWDOWN_DETERIORATION):
        return selected, trials, 'validation_weak'
    if not acceptable_front_ranks(front_ranks):
        return selected, trials, 'top5_weak'
    return selected, trials, 'recommended'


def acceptable_front_ranks(result):
    return bool(result and result['improvement_pct'] >= 0
                and result['challenger_drawdown_pct'] >= result['baseline_drawdown_pct'] - MAX_DRAWDOWN_DETERIORATION)


def _index_prices(session, days):
    codes = (INDEX_BY_MARKET['SH'], INDEX_BY_MARKET['SZ'])
    return {(code, day): positive_decimal(close) for code, day, close in session.exec(
        select(IndexDaily.code, IndexDaily.trade_date, IndexDaily.close).where(
            IndexDaily.code.in_(codes), IndexDaily.trade_date.in_(days))).all()}


def execution_dates(days, positions):
    return sorted({days[i + offset] for i in positions for offset in (1, HORIZON)})


def record_sample(row, trade, excess, verified_limits):
    row['picked'] += 1
    row['verified_limits'] = row.get('verified_limits', 0) + verified_limits
    if excess is not None and isfinite(excess):
        row['observed'] += 1
        row['sum_excess'] += excess
    record_execution(row['execution'], trade, excess)


def sample_signals(session, days, positions, options):
    width = DEFAULT_RULES['history_days'] + 1
    universes = historical_universes(session, [days[i] for i in positions])
    stocks = set().union(*(universe.keys() for universe in universes.values()))
    quotes = _history(session, stocks, days)
    indices = _index_prices(session, days)
    entry_exit = execution_dates(days, positions)
    bars, index_open = opening_data(session, stocks, entry_exit, tuple(INDEX_BY_MARKET.values()))
    limits = daily_limits(session, entry_exit)
    rules = [compile_rules(option) for option in options]
    lower_move = min(Decimal(str(rule['min_change_pct'])) for rule in rules)
    groups = {i: [_daily() for _ in options] for i in positions}
    ranks = {i: [[] for _ in options] for i in positions}
    coverage = {i: {'eligible': 0, 'quoted': 0, 'liquid': 0, 'complete': 0} for i in positions}

    for code in sorted(stocks):
        history = quotes.get(code, {})
        prices, amounts = [], []
        for day in days:
            close, amount, factor = history.get(day, (None, None, None))
            price, factor_value = positive_decimal(close), positive_decimal(factor)
            prices.append(price * factor_value if price is not None and factor_value is not None else None)
            amounts.append(positive_decimal(amount))
        for i in positions:
            day = days[i]
            exchange = universes.get(day, {}).get(code)
            if exchange is None:
                continue
            code_index = INDEX_BY_MARKET[exchange]
            stats = coverage[i]
            stats['eligible'] += 1
            if prices[i] is None or amounts[i] is None:
                continue
            stats['quoted'] += 1
            if amounts[i] < DEFAULT_RULES['min_amount']:
                continue
            stats['liquid'] += 1
            window_start = i - width + 1
            if (not all(prices[window_start:i + 1])
                    or not all(amounts[i - DEFAULT_RULES['amount_days']:i])):
                continue
            stats['complete'] += 1
            move = (prices[i] / prices[i - 1] - 1) * 100
            if not lower_move <= move <= DEFAULT_RULES['max_change_pct']:
                continue
            metrics = _metrics(history, days[window_start:i + 1])
            if metrics is None:
                continue
            matches = [j for j, rule in enumerate(rules) if all(_checks(metrics, rule).values())]
            if not matches:
                continue
            entry = days[i + 1]
            end = days[i + HORIZON]
            start_index, end_index = indices.get((code_index, day)), indices.get((code_index, end))
            excess = None
            if prices[i + HORIZON] is not None and start_index and end_index:
                excess = float((prices[i + HORIZON] / prices[i] - end_index / start_index) * 100)
            entry_limit, exit_limit = limits.get((code, entry)), limits.get((code, end))
            verified = bool(entry_limit and exit_limit)
            trade = execution_path(bars.get((code, entry)), bars.get((code, end)),
                                   [history.get(d, (None, None, None)) for d in days[i + 1:i + HORIZON + 1]],
                                   prices[i], index_open.get((code_index, entry)), end_index,
                                   entry_limit=entry_limit, exit_limit=exit_limit) if verified else ('unavailable', None, None)
            for j in matches:
                record_sample(groups[i][j], trade, excess, verified)
                ranks[i][j].append((candidate_rank(code, metrics), trade, excess, verified))

    for i in positions:
        for j, row in enumerate(groups[i]):
            front = row['top5'] = _daily()
            for _, trade, excess, verified in sorted(ranks[i][j], key=lambda sample: sample[0])[:5]:
                record_sample(front, trade, excess, verified)

    valid = {
        i for i, row in coverage.items()
        if row['eligible'] and row['quoted'] >= row['eligible'] * 0.90
        and row['liquid'] and row['complete'] >= row['liquid'] * 0.85
    }
    return groups, valid


def calculate(session, *, now=None, calendar=None, refresh=False):
    current = utc(now or utc_now()).astimezone(SH)
    today = current.date()
    read_calendar = calendar or EtfService().cached_trade_dates
    versions = timeline(session)
    active = version_view(as_of(versions, today))
    options = adjacent_options(active['parameters'])
    report = {
        'id': uuid4().hex, 'status': 'coverage_missing', 'generated_at': current.isoformat(),
        'base_id': active['id'], 'base_parameters': active['parameters'],
        'analysis_date': None, 'horizon': HORIZON, 'basis': 'next_open_net', 'training': None,
        'holdout': None, 'selected': None, 'trials': [],
    }
    cached = read_calendar(today - timedelta(days=120), today)
    if cached is None:
        return report
    closed = sorted(day for day in set(cached[0]) if day < today or (day == today and current.hour >= 15))
    last_quote = session.exec(select(func.max(StockDailyQuote.trade_date)).where(
        StockDailyQuote.trade_date.in_(closed))).one() if closed else None
    index_map = _index_prices(session, closed)
    complete = [
        day for day in closed if last_quote and day <= last_quote
        and all(index_map.get((INDEX_BY_MARKET[market], day)) for market in ('SH', 'SZ'))
    ]
    needed = DEFAULT_RULES['history_days'] + TRAIN_DAYS + HORIZON + HOLDOUT_DAYS + HORIZON
    days = [day for day in closed if complete and day <= complete[-1]][-needed:]
    if len(days) < needed:
        return report
    report['analysis_date'] = str(days[-1])
    if sum(day > days[-1] for day in closed) > MAX_DATA_LAG:
        report['status'] = 'stale_data'
        return report
    train = list(range(DEFAULT_RULES['history_days'], DEFAULT_RULES['history_days'] + TRAIN_DAYS))
    test_start = train[-1] + HORIZON + 1
    test = list(range(test_start, test_start + HOLDOUT_DAYS))
    indexed = {
        i for i in train + test
        if all(index_map.get((INDEX_BY_MARKET[market], days[j]))
               for market in ('SH', 'SZ') for j in (i, i + HORIZON))
    }
    for name, sample in [('training', train), ('holdout', test)]:
        report[name] = {'start': str(days[sample[0]]), 'end': str(days[sample[-1]]),
                        'days': len(sample), 'covered_days': None,
                        'index_days': sum(i in indexed for i in sample)}
    last_adopted = next((version_view(row) for row in versions if row.action == 'adopt'), None)
    if last_adopted:
        used_until = last_adopted['evidence']['holdout']['end']
        if report['holdout']['start'] <= used_until or versions[0].id != active['id']:
            return {**report, 'status': 'waiting_new_samples', 'used_until': used_until}
    signal_days = [days[i] for i in train + test]
    limit_days = execution_dates(days, train + test)
    if refresh:
        refresh_universes(session, signal_days)
        refresh_limits(session, now=current, days=limit_days)
    report['history_coverage'] = {
        'pool_days': len(historical_universes(session, signal_days)), 'required_pool_days': len(signal_days),
        'limit_days': len({day for _, day in daily_limits(session, limit_days)}), 'required_limit_days': len(limit_days),
    }
    groups, valid = sample_signals(session, days, train + test, options)
    report['execution'] = summarize_execution([groups[i][0] for i in train + test if i in valid and i in indexed])
    records = [groups[i][0] for i in train + test]
    report['history_coverage'].update(attempted=sum(row['picked'] for row in records),
                                      verified_limits=sum(row.get('verified_limits', 0) for row in records))
    for name, sample in [('training', train), ('holdout', test)]:
        report[name]['covered_days'] = sum(i in valid for i in sample)
    if sum(i in valid for i in train) < 7 or any(i not in valid for i in test):
        return report
    comparable = valid & indexed
    if sum(i in comparable for i in train) < 7 or any(i not in comparable for i in test):
        return {**report, 'status': 'index_missing'}
    selected, trials, status = evaluate_options([groups[i] for i in train if i in comparable],
                                                [groups[i] for i in test], options)
    return {**report, 'status': status, 'selected': selected, 'trials': trials}


def dashboard(session, store=None, now=None):
    store = store or RuntimeStore()
    instant = utc(now or utc_now()).astimezone(SH)
    today = instant.date()
    rows = timeline(session)
    active = version_view(as_of(rows, today))
    latest = version_view(rows[0] if rows else None)
    report = store.read(STATE_KEY)
    return {'active': active, 'latest': latest, 'report': report,
            'versions': [version_view(row) for row in rows[:10]] + [version_view(None)],
            'effective_on': next_session(today)}


def schedule_adjustment(session, report, *, now=None, calendar=None):
    if report['status'] != 'recommended' or report.get('basis') != 'next_open_net':
        return report
    current = utc(now or utc_now()).astimezone(SH)
    if current.date() != datetime.fromisoformat(report['generated_at']).date():
        return {**report, 'schedule_issue': '校准已跨日，将在下一次运行时重新计算。'}
    try:
        version = append_version(session, report['base_id'], report['selected']['parameters'],
                                 'adopt', report, now=current, calendar=calendar)
    except ValueError as error:
        return {**report, 'schedule_issue': str(error)}
    return {**report, 'scheduled_version': version['version'], 'effective_on': version['effective_on']}


@tracked_job('strategy-calibration')
def run_calibration(session, store=None):
    store = store or RuntimeStore()
    report = schedule_adjustment(session, calculate(session, refresh=True))
    store.write(STATE_KEY, report)
    return report


def rollback(session, expected_id, now=None, calendar=None):
    rows = timeline(session)
    latest = rows[0] if rows else None
    if not latest or latest.id != expected_id:
        raise ValueError('没有可恢复的上一个版本，或版本已经变化')
    previous = version_view(next((row for row in rows if row.id == latest.previous_id), None))
    return append_version(session, expected_id, previous['parameters'], 'rollback',
                          {'restored_version': previous['version']}, now=now, calendar=calendar)

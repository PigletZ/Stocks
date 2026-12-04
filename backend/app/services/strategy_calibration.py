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
from .strategy_discovery import _checks, _history, _metrics, _pool_issue, _universe
from .strategy_execution import opening_data, next_open, summarize_execution
from .strategy_index_confirmation import INDEX_BY_MARKET
from .strategy_rules import DEFAULT_RULES, TUNING, append_version, as_of, compile_rules, next_session, timeline, version_view


HORIZON = 3
TRAIN_DAYS = 10
HOLDOUT_DAYS = 5
MIN_ADVANTAGE = 0.2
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
    return {'picked': 0, 'observed': 0, 'sum_excess': 0.0}


def compare(days, index, need_days, need_samples):
    pairs = []
    for day in days:
        baseline, challenger = day[0], day[index]
        if all(row['picked'] and row['observed'] >= 0.85 * row['picked'] for row in (baseline, challenger)):
            pairs.append((baseline, challenger))
    samples = [sum(pair[i]['observed'] for pair in pairs) for i in (0, 1)]
    if (len(pairs) < need_days or min(samples) < need_samples
            or not 0.5 * samples[0] <= samples[1] <= 1.5 * samples[0]):
        return None
    means = [mean(pair[i]['sum_excess'] / pair[i]['observed'] for pair in pairs) for i in (0, 1)]
    return {
        'days': len(pairs), 'baseline_samples': samples[0], 'challenger_samples': samples[1],
        'baseline_excess_pct': round(means[0], 4), 'challenger_excess_pct': round(means[1], 4),
        'improvement_pct': round(means[1] - means[0], 4),
        'better_days': sum(b['sum_excess'] / b['observed'] > a['sum_excess'] / a['observed'] for a, b in pairs),
    }


def evaluate_options(training, holdout, options):
    """验证只看训练选中的一项，不从验证集再挑看起来最好的选项。"""
    trials = [{'parameters': option, 'training': compare(training, i, 7, 25)}
              for i, option in enumerate(options[1:], 1)]
    ranked = [(row['training']['improvement_pct'], i) for i, row in enumerate(trials, 1)
              if row['training'] and row['training']['improvement_pct'] >= MIN_ADVANTAGE]
    if not ranked:
        return None, trials, 'training_weak'
    _, index = max(ranked, key=lambda pair: pair[0])
    validation = compare(holdout, index, HOLDOUT_DAYS, 15)
    selected = {**trials[index - 1], 'validation': validation}
    if validation is None:
        return selected, trials, 'validation_missing'
    if validation['improvement_pct'] < MIN_ADVANTAGE or validation['better_days'] < 3:
        return selected, trials, 'validation_weak'
    return selected, trials, 'recommended'


def _index_prices(session, days):
    codes = (INDEX_BY_MARKET['SH'], INDEX_BY_MARKET['SZ'])
    return {(code, day): positive_decimal(close) for code, day, close in session.exec(
        select(IndexDaily.code, IndexDaily.trade_date, IndexDaily.close).where(
            IndexDaily.code.in_(codes), IndexDaily.trade_date.in_(days))).all()}


def sample_signals(session, days, positions, options):
    width = DEFAULT_RULES['history_days'] + 1
    stocks = _universe(session, days[max(positions)])
    quotes = _history(session, stocks, days)
    indices = _index_prices(session, days)
    bars, index_open = opening_data(session, stocks, [days[i + 1] for i in positions], tuple(INDEX_BY_MARKET.values()))
    rules = [compile_rules(option) for option in options]
    lower_move = min(Decimal(str(rule['min_change_pct'])) for rule in rules)
    groups = {i: [_daily() for _ in options] for i in positions}
    for daily in groups.values():
        daily[0]['execution'] = dict.fromkeys(('simulated', 'unavailable', 'locked', 'close_sum', 'open_sum'), 0)
    coverage = {i: {'eligible': 0, 'quoted': 0, 'liquid': 0, 'complete': 0} for i in positions}

    for code, stock in stocks.items():
        history = quotes.get(code, {})
        prices, amounts = [], []
        for day in days:
            close, amount, factor = history.get(day, (None, None, None))
            price, factor_value = positive_decimal(close), positive_decimal(factor)
            prices.append(price * factor_value if price is not None and factor_value is not None else None)
            amounts.append(positive_decimal(amount))
        code_index = INDEX_BY_MARKET[stock.exchange]
        for i in positions:
            day = days[i]
            if _pool_issue(stock, day) is not None:
                continue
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
            end = days[i + HORIZON]
            start_index, end_index = indices.get((code_index, day)), indices.get((code_index, end))
            excess = None
            if prices[i + HORIZON] is not None and start_index and end_index:
                excess = float((prices[i + HORIZON] / prices[i] - end_index / start_index) * 100)
            for j, rule in enumerate(rules):
                if all(_checks(metrics, rule).values()):
                    row = groups[i][j]
                    row['picked'] += 1
                    if excess is not None and isfinite(excess):
                        row['observed'] += 1
                        row['sum_excess'] += excess
                    if j == 0:
                        entry = days[i + 1]
                        execution = row['execution']
                        status, outcome = next_open(bars.get((code, entry)), history.get(entry, (None, None, None)),
                                                    prices[i], prices[i + HORIZON],
                                                    index_open.get((code_index, entry)), end_index)
                        if status == 'simulated' and (excess is None or not isfinite(excess) or not isfinite(outcome)):
                            status = 'unavailable'
                        execution[status] += 1
                        if status == 'simulated':
                            execution['close_sum'] += excess
                            execution['open_sum'] += outcome

    valid = {
        i for i, row in coverage.items()
        if row['eligible'] and row['quoted'] >= row['eligible'] * 0.90
        and row['liquid'] and row['complete'] >= row['liquid'] * 0.85
    }
    return groups, valid


def calculate(session, *, now=None, calendar=None):
    current = utc(now or utc_now()).astimezone(SH)
    today = current.date()
    read_calendar = calendar or EtfService().cached_trade_dates
    versions = timeline(session)
    active = version_view(as_of(versions, today))
    options = adjacent_options(active['parameters'])
    report = {
        'id': uuid4().hex, 'status': 'coverage_missing', 'generated_at': current.isoformat(),
        'base_id': active['id'], 'base_parameters': active['parameters'],
        'analysis_date': None, 'horizon': HORIZON, 'training': None,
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
    groups, valid = sample_signals(session, days, train + test, options)
    report['execution'] = summarize_execution([groups[i][0] for i in train + test if i in valid and i in indexed])
    if last_adopted:
        used_until = last_adopted['evidence']['holdout']['end']
        if report['holdout']['start'] <= used_until or versions[0].id != active['id']:
            return {**report, 'status': 'waiting_new_samples', 'used_until': used_until}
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
    if report['status'] != 'recommended':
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
    report = schedule_adjustment(session, calculate(session))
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

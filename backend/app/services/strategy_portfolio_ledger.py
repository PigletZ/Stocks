"""Settle both paper portfolios and preserve each superseded daily record."""
import json
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, or_
from sqlmodel import select

from ..models import IndexDaily, StockDailyQuote, StrategyPortfolioDay, StrategyPortfolioRevision, StrategyShortSnapshot
from .etf_service import EtfService
from .holding_scope import SH, utc
from .job_monitor import record_progress, tracked_job
from .price_basis import positive_decimal
from .runtime_state import utc_now
from .strategy_discovery import _history
from .strategy_execution import adjusted_close, opening_data
from .strategy_index_confirmation import INDEX_BY_MARKET
from .strategy_observation_portfolio import MISSING_QUOTE, Portfolio, SLOTS, advance_day, portfolio_summary
from .strategy_price_limits import daily_limits


GROUPS = ('top5', 'rank6_10')
BENCHMARK_CODES = (INDEX_BY_MARKET['SH'], INDEX_BY_MARKET['SZ'])
FILL_EVENTS = {'buy', 'buy_locked', 'buy_unavailable', 'sell', 'exit_locked', 'unavailable'}


def complete_quotes(session, day, previous):
    count = func.count(StockDailyQuote.id)
    rows = dict(session.exec(select(StockDailyQuote.trade_date, count).where(
        StockDailyQuote.trade_date.in_([day, previous]), StockDailyQuote.close > 0, StockDailyQuote.amount > 0,
    ).group_by(StockDailyQuote.trade_date)).all())
    reference = rows.get(previous, 0)
    return reference > 0 and rows.get(day, 0) >= .90 * reference


def pending_dates():
    payload = StrategyPortfolioDay.payload_json
    return or_(func.json_type(payload, '$.rank6_10').is_(None), func.json_array_length(payload, '$.issues') > 0)


def record_fill_issues(result, holdings, group, prices, day, suspended):
    issues = []
    for event in result['events']:
        if event['action'] not in FILL_EVENTS:
            continue
        code = event['code']
        phase = 'exit' if event['action'] in ('sell', 'exit_locked', 'unavailable') else 'entry'
        fields = []
        if event['action'] in ('buy_unavailable', 'unavailable'):
            fields.append('fill')
        if not event['official']:
            fields.append('limit')
        if fields:
            issues.append({'group': group, 'code': code, 'phase': phase, 'fields': fields})
    for code in sorted(holdings.keys() - suspended):
        if adjusted_close(prices.get(code, {}).get(day, MISSING_QUOTE)) is None:
            issues.append({'group': group, 'code': code, 'phase': 'mark', 'fields': ['close']})
    return issues


def benchmark_day(closes, previous, first):
    complete = all(closes)
    base = [str(close) for close in closes] if first and complete else (previous or {}).get('base')
    peak, worst = (previous or {}).get('peak', 1), (previous or {}).get('worst', 0)
    equity = drawdown = None
    if base and complete:
        equity = float(sum(close / Decimal(start) for close, start in zip(closes, base)) / len(base))
        peak = max(peak, equity)
        drawdown = min(0, (equity / peak - 1) * 100)
        worst = min(worst, drawdown)
    return {'base': base, 'equity': equity, 'drawdown_pct': drawdown, 'peak': peak, 'worst': worst}


def settle_day(session, day, previous, portfolios, prior, original, read_suspensions):
    archive = session.get(StrategyShortSnapshot, previous) if previous else None
    ranked = [row['code'] for row in json.loads(archive.payload_json)['items'][:2 * SLOTS]] if archive else []
    signals = dict(zip(GROUPS, (ranked[:SLOTS], ranked[SLOTS:])))
    codes = set(ranked).union(*(portfolio.positions for portfolio in portfolios.values()))
    prices = _history(session, codes, [previous, day]) if codes else {}
    bars, _ = opening_data(session, codes, [day], ()) if codes else ({}, {})
    limits = daily_limits(session, [day]) if codes else {}
    missing = {code for code in codes if (code, day) not in bars
               and adjusted_close(prices.get(code, {}).get(day, MISSING_QUOTE)) is None}
    suspended = missing.intersection((original or {}).get('suspended', []))
    if read_suspensions and missing - suspended:
        suspended.update(missing.intersection(read_suspensions(day)))
    payload = {'issues': [], 'suspended': sorted(suspended)}
    for group, portfolio in portfolios.items():
        day_result = advance_day(portfolio, day, previous, signals[group], prices, bars, limits, suspended)
        old = prior if group == 'top5' else (prior or {}).get(group)
        state = {'state': portfolio.dump(), 'daily': day_result,
                 'worst': min((old or {}).get('worst', 0), day_result['drawdown_pct'])}
        if group == 'top5':
            payload.update(state)
        else:
            payload[group] = state
        payload['issues'].extend(record_fill_issues(day_result, portfolio.positions, group, prices, day, suspended))
    index_close = dict(session.exec(select(IndexDaily.code, IndexDaily.close).where(
        IndexDaily.code.in_(BENCHMARK_CODES), IndexDaily.trade_date == day)).all())
    closes = [positive_decimal(index_close.get(code)) for code in BENCHMARK_CODES]
    payload['benchmark'] = benchmark_day(closes, (prior or {}).get('benchmark'), previous is None)
    if not all(closes):
        payload['issues'].append({'group': 'benchmark', 'code': None, 'phase': 'mark', 'fields': ['indices']})
    return payload


def store_day(session, day, saved, payload, original, instant):
    if original == payload:
        return False
    serialized = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    if saved:
        revisions = session.exec(select(func.max(StrategyPortfolioRevision.revision)).where(
            StrategyPortfolioRevision.trade_date == day)).one()
        reason = 'comparison_added' if 'rank6_10' not in original else (
            'data_rechecked' if original['issues'] else 'earlier_day_rechecked')
        session.add(StrategyPortfolioRevision(trade_date=day, revision=(revisions or 0) + 1,
                                              recorded_at=saved.recorded_at, replaced_at=instant,
                                              reason=reason, payload_json=saved.payload_json))
        saved.recorded_at, saved.payload_json = instant, serialized
    else:
        session.add(StrategyPortfolioDay(trade_date=day, recorded_at=instant, payload_json=serialized))
    return True


@tracked_job('strategy-short-portfolio')
def advance_portfolio(session, *, now=None, calendar=None, read_suspensions=None):
    instant = utc(now or utc_now())
    local = instant.astimezone(SH)
    end = local.date() if local.hour >= 15 else local.date() - timedelta(days=1)
    first = session.exec(select(func.min(StrategyShortSnapshot.trade_date))).one()
    if first is None or first > end:
        return 0
    retry = session.exec(select(func.min(StrategyPortfolioDay.trade_date)).where(pending_dates())).one()
    checkpoint = select(StrategyPortfolioDay).order_by(StrategyPortfolioDay.trade_date.desc()).limit(1)
    if retry is not None:
        checkpoint = checkpoint.where(StrategyPortfolioDay.trade_date < retry)
    saved = session.exec(checkpoint).first()
    previous = saved.trade_date if saved else None
    if previous and previous >= end:
        return 0
    start = previous or first
    cached = (calendar or EtfService().cached_trade_dates)(start, end)
    if cached is None:
        record_progress(deferred=1, message='观察组合等待官方交易日历')
        return 0
    dates = sorted({day for day in cached[0] if start <= day <= end and (previous is None or day > previous)})
    prior = json.loads(saved.payload_json) if saved else None
    portfolios = {group: Portfolio.restore((prior if group == 'top5' else prior[group])['state'])
                  if prior else Portfolio() for group in GROUPS}
    written = pending = 0
    market_wait = None
    for day in dates:
        current = session.get(StrategyPortfolioDay, day)
        if current is None and previous and not complete_quotes(session, day, previous):
            market_wait = day
            break
        original = json.loads(current.payload_json) if current else None
        payload = settle_day(session, day, previous, portfolios, prior, original, read_suspensions)
        written += store_day(session, day, current, payload, original, instant.replace(tzinfo=None))
        pending += bool(payload['issues'])
        previous, prior = day, payload
    # The superseded records and every dependent day become visible in one transaction.
    if written:
        session.commit()
        record_progress(succeeded=written, written_rows=written,
                        message=f'观察组合记录至 {previous}', unit='交易日')
    if market_wait:
        record_progress(deferred=1, message=f'{market_wait} 组合等待完整收盘报价')
    elif pending:
        record_progress(deferred=pending, message=f'{pending} 期组合日结等待个股或指数资料')
    elif dates and not written:
        record_progress(skipped=1, confirmed_skip=True, message='组合日结已核对')
    return written


def revision_view(session, days):
    grouped = defaultdict(list)
    for revision in session.exec(select(StrategyPortfolioRevision).where(
        StrategyPortfolioRevision.trade_date.in_(days)).order_by(
        StrategyPortfolioRevision.trade_date.desc(), StrategyPortfolioRevision.revision.desc())):
        old = json.loads(revision.payload_json)
        grouped[revision.trade_date].append({
            'number': revision.revision, 'recorded_at': utc(revision.recorded_at).isoformat(),
            'replaced_at': utc(revision.replaced_at).isoformat(), 'reason': revision.reason,
            'top5': {key: old['daily'][key] for key in ('equity', 'buys', 'sells')},
            'rank6_10': {key: old['rank6_10']['daily'][key] for key in ('equity', 'buys', 'sells')}
            if 'rank6_10' in old else None,
            'issues': old.get('issues', []),
        })
    return grouped


def read_portfolio(session, through, limit):
    table = StrategyPortfolioDay
    saved = list(reversed(session.exec(select(table).where(table.trade_date <= through)
                                       .order_by(table.trade_date.desc()).limit(limit)).all()))
    if not saved:
        return None
    payloads = [json.loads(row.payload_json) for row in saved]
    first = session.exec(select(func.min(table.trade_date))).one()
    earliest = session.exec(select(func.min(table.trade_date)).where(table.trade_date <= through, pending_dates())).one()
    revisions = revision_view(session, [row.trade_date for row in saved])
    daily = [{**row['daily'], 'issues': row.get('issues', []), 'revisions': revisions[snapshot.trade_date]}
             for snapshot, row in zip(saved, payloads)]
    result = portfolio_summary(daily, started_on=str(first), peak_drawdown=payloads[-1]['worst'])
    comparison = None
    if 'rank6_10' in payloads[-1]:
        peers = [row['rank6_10']['daily'] for row in payloads if 'rank6_10' in row]
        rank = portfolio_summary(peers, started_on=str(first), peak_drawdown=payloads[-1]['rank6_10']['worst'])
        benchmark = payloads[-1]['benchmark']
        comparison = {'rank6_10': rank, 'benchmark': {
            'net_return_pct': (benchmark['equity'] - 1) * 100 if benchmark['equity'] is not None else None,
            'max_drawdown_pct': benchmark['worst'] if benchmark['equity'] is not None else None,
            'days': [{'date': str(snapshot.trade_date), 'equity': (row.get('benchmark') or {}).get('equity')}
                     for snapshot, row in zip(saved, payloads)],
        }}
    return {**result, 'through': str(saved[-1].trade_date), 'first_pending': str(earliest) if earliest else None,
            'comparison': comparison}

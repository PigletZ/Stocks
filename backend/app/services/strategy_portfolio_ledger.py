"""Settle both paper portfolios and preserve each superseded daily record."""
import json
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, or_
from sqlmodel import select

from ..models import DataRevision, IndexDaily, Stock, StockDailyQuote, StrategyPortfolioDay, StrategyPortfolioRevision, StrategyShortSnapshot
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
REVISION_FIELDS = {'stock_quotes': ('close', 'amount'), 'stock_factors': ('factor',), 'index': ('close',),
                   'stock_daily_bars': ('open', 'high', 'low', 'close', 'volume'),
                   'strategy_limits': ('upper_price', 'lower_price')}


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


def corrected_dates(session, end, instant):
    revisions = DataRevision
    ledger = StrategyPortfolioDay
    records = session.exec(select(revisions, ledger.payload_json).join(
        ledger, ledger.trade_date == revisions.business_date).where(
        revisions.source.in_(REVISION_FIELDS), revisions.business_date <= end,
        revisions.captured_at > ledger.recorded_at, revisions.captured_at <= instant,
    ).order_by(revisions.id))
    affected, watched = defaultdict(list), {}
    for revision, payload in records:
        before, after = json.loads(revision.before_json), json.loads(revision.after_json)
        if not any(before.get(key) != after.get(key) for key in REVISION_FIELDS[revision.source]):
            continue
        if revision.source == 'index':
            if revision.subject in BENCHMARK_CODES:
                affected[revision.business_date].append(revision.id)
            continue
        day = revision.business_date
        if day not in watched:
            state = json.loads(payload)
            codes = set(state.get('inputs', []))
            for group in (state, state.get('rank6_10', {})):
                codes.update(group.get('state', {}).get('positions', {}))
                codes.update(event['code'] for event in group.get('daily', {}).get('events', []))
            archive = session.get(StrategyShortSnapshot, day)
            if archive:
                codes.update(row['code'] for row in json.loads(archive.payload_json)['items'][:2 * SLOTS])
            watched[day] = codes
        if revision.subject in watched[day]:
            affected[day].append(revision.id)
    return affected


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
    payload = {'issues': [], 'suspended': sorted(suspended), 'inputs': sorted(codes)}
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


def store_day(session, day, saved, payload, original, instant, corrections):
    if corrections:
        payload['source_revisions'] = corrections
    elif original and 'source_revisions' in original:
        payload['source_revisions'] = original['source_revisions']
    if original == payload:
        return False
    serialized = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    if saved:
        revisions = session.exec(select(func.max(StrategyPortfolioRevision.revision)).where(
            StrategyPortfolioRevision.trade_date == day)).one()
        if corrections:
            reason = 'source_corrected'
        elif 'rank6_10' not in original:
            reason = 'comparison_added'
        else:
            reason = 'data_rechecked' if original['issues'] else 'earlier_day_rechecked'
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
    checked_at = instant.replace(tzinfo=None)
    corrections = corrected_dates(session, end, checked_at)
    pending_day = session.exec(select(func.min(StrategyPortfolioDay.trade_date)).where(pending_dates())).one()
    retry = min([*corrections, *([pending_day] if pending_day else [])], default=None)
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
    portfolios = {}
    for group in GROUPS:
        previous_group = (prior if group == 'top5' else prior[group]) if prior else None
        if previous_group:
            daily = previous_group['daily']
            portfolios[group] = Portfolio.restore(previous_group['state'], daily['date'] if daily['stale'] == 0 else None)
        else:
            portfolios[group] = Portfolio()
    written = pending = 0
    market_wait = None
    for day in dates:
        current = session.get(StrategyPortfolioDay, day)
        if current is None and previous and not complete_quotes(session, day, previous):
            market_wait = day
            break
        original = json.loads(current.payload_json) if current else None
        payload = settle_day(session, day, previous, portfolios, prior, original, read_suspensions)
        written += store_day(session, day, current, payload, original, checked_at, corrections.get(day))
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


def delayed_positions(payload):
    state, daily = payload['state'], payload['daily']
    equity = Decimal(str(daily['equity']))
    delayed = []
    for event in daily['events']:
        if event.get('phase') != 'exit':
            continue
        code = event['code']
        position = state['positions'].get(code)
        if position is None:
            continue
        mark = Decimal(position['mark'])
        mark_on, mark_source = position.get('mark_on'), position.get('mark_source')
        if mark_on is None and daily['stale'] == 0:
            mark_on, mark_source = daily['date'], 'close'
        delayed.append({
            'code': code, 'reason': event['action'], 'official': event['official'],
            'sessions': state['session_no'] - position['expires'] + 1,
            'weight_pct': float(100 * Decimal(position['units']) * mark / equity),
            'mark_price': float(mark), 'mark_on': mark_on, 'mark_source': mark_source,
        })
    return sorted(delayed, key=lambda row: (-row['sessions'], -row['weight_pct'], row['code']))


def delayed_view(session, latest):
    result = {group: delayed_positions(payload) for group, payload in
              (('top5', latest), ('rank6_10', latest.get('rank6_10'))) if payload is not None}
    codes = {row['code'] for rows in result.values() for row in rows}
    names = dict(session.exec(select(Stock.code, Stock.name).where(Stock.code.in_(codes))).all()) if codes else {}
    for rows in result.values():
        for row in rows:
            row['name'] = names.get(row['code'], row['code'])
    return result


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
    daily = [{**row['daily'], 'issues': row.get('issues', []), 'source_revisions': row.get('source_revisions', []),
              'revisions': revisions[snapshot.trade_date]}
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
            'comparison': comparison, 'delayed_positions': delayed_view(session, payloads[-1])}

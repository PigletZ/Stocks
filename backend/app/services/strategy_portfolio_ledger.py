"""Advance and read the persistent closing ledger of the top-five portfolio."""
import json
from datetime import timedelta

from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import select

from ..models import StockDailyQuote, StrategyPortfolioDay, StrategyShortSnapshot
from .etf_service import EtfService
from .holding_scope import SH, utc
from .job_monitor import record_progress, tracked_job
from .runtime_state import utc_now
from .strategy_discovery import _history
from .strategy_execution import opening_data
from .strategy_observation_portfolio import Portfolio, SLOTS, advance_day, portfolio_summary
from .strategy_price_limits import daily_limits


def complete_quotes(session, day, previous):
    count = func.count(StockDailyQuote.id)
    rows = dict(session.exec(select(StockDailyQuote.trade_date, count).where(
        StockDailyQuote.trade_date.in_([day, previous]), StockDailyQuote.close > 0, StockDailyQuote.amount > 0,
    ).group_by(StockDailyQuote.trade_date)).all())
    reference = rows.get(previous, 0)
    return reference > 0 and rows.get(day, 0) >= .90 * reference


@tracked_job('strategy-short-portfolio')
def advance_portfolio(session, *, now=None, calendar=None):
    instant = utc(now or utc_now())
    local = instant.astimezone(SH)
    today = local.date()
    end = today if local.hour >= 15 else today - timedelta(days=1)
    first = session.exec(select(func.min(StrategyShortSnapshot.trade_date))).one()
    if first is None or first > end:
        return 0
    saved = session.exec(select(StrategyPortfolioDay).order_by(StrategyPortfolioDay.trade_date.desc()).limit(1)).first()
    previous = saved.trade_date if saved else None
    if previous and previous >= end:
        return 0
    start = previous or first
    read_calendar = calendar or EtfService().cached_trade_dates
    cached = read_calendar(start, end)
    if cached is None:
        record_progress(deferred=1, message='观察组合等待官方交易日历')
        return 0
    dates = sorted({day for day in cached[0] if start <= day <= end and (previous is None or day > previous)})
    state = json.loads(saved.payload_json) if saved else None
    portfolio = Portfolio.restore(state['state']) if state else Portfolio()
    worst = state['worst'] if state else 0
    written = 0
    for day in dates:
        if previous and not complete_quotes(session, day, previous):
            record_progress(deferred=1, message=f'{day} 组合等待完整收盘报价')
            break
        archive = session.get(StrategyShortSnapshot, previous) if previous else None
        signals = [row['code'] for row in json.loads(archive.payload_json)['items'][:SLOTS]] if archive else []
        codes = set(signals) | portfolio.positions.keys()
        prices = _history(session, codes, [previous, day]) if codes and previous else {}
        bars, _ = opening_data(session, codes, [day], ()) if codes else ({}, {})
        result = advance_day(portfolio, day, previous, signals, prices, bars, daily_limits(session, [day]) if codes else {})
        worst = min(worst, result['drawdown_pct'])
        payload = {'state': portfolio.dump(), 'daily': result, 'worst': worst}
        statement = insert(StrategyPortfolioDay).values(trade_date=day, recorded_at=instant.replace(tzinfo=None),
                                                        payload_json=json.dumps(payload, ensure_ascii=False, allow_nan=False))
        session.exec(statement.on_conflict_do_nothing(index_elements=['trade_date']))
        session.commit()
        previous = day
        written += 1
    if written:
        record_progress(succeeded=written, written_rows=written,
                        message=f'连续观察组合记录至 {previous}', unit='交易日')
    return written


def read_portfolio(session, through, limit):
    saved = list(reversed(session.exec(select(StrategyPortfolioDay).where(StrategyPortfolioDay.trade_date <= through)
                                       .order_by(StrategyPortfolioDay.trade_date.desc()).limit(limit)).all()))
    if not saved:
        return None
    payloads = [json.loads(row.payload_json) for row in saved]
    first = session.exec(select(func.min(StrategyPortfolioDay.trade_date))).one()
    result = portfolio_summary([row['daily'] for row in payloads], started_on=str(first),
                               peak_drawdown=payloads[-1]['worst'])
    return {**result, 'through': str(saved[-1].trade_date)}

"""Compare close-signal returns and an indicative next-session open fill."""
from datetime import datetime, time
from decimal import Decimal
from math import isfinite
from statistics import mean

from sqlmodel import select

from ..models import Bar, IndexDaily
from .price_basis import positive_decimal
from .review_records import chunks


ROUND_TRIP_COST_PCT = Decimal('.25')
HORIZON = 3


def opening_data(session, codes, days, indices):
    stamps = [datetime.combine(day, time.min) for day in days]
    bars = {}
    for batch in chunks(sorted(codes), size=300):
        for code, stamp, opening, high, low, close, volume in session.exec(select(
            Bar.stock_code, Bar.timestamp, Bar.open, Bar.high, Bar.low, Bar.close, Bar.volume,
        ).where(Bar.stock_code.in_(batch), Bar.timestamp.in_(stamps), Bar.interval == '1d', Bar.adjusted.is_(False))):
            bars[code, stamp.date()] = (opening, high, low, close, volume)
    benchmarks = dict(((code, day), positive_decimal(opening)) for code, day, opening in session.exec(
        select(IndexDaily.code, IndexDaily.trade_date, IndexDaily.open).where(
            IndexDaily.code.in_(indices), IndexDaily.trade_date.in_(days))))
    return bars, benchmarks


def opening_fill(bar, quote, previous_adjusted):
    if bar is None or not previous_adjusted:
        return 'unavailable', None
    opening, high, low, close, volume = map(positive_decimal, bar)
    quote_close, amount, factor = map(positive_decimal, quote)
    if not all((opening, high, low, close, volume, quote_close, amount, factor)):
        return 'unavailable', None
    if not low <= opening <= high or abs(close - quote_close) > Decimal('.01'):
        return 'unavailable', None
    if opening == high == low and opening * factor > previous_adjusted:
        return 'locked', None
    return 'simulated', opening * factor


def closing_fill(bar, quote, previous_adjusted):
    price = adjusted_close(quote)
    if bar is None or price is None:
        return 'unavailable', None
    _, high, low, close, volume = map(positive_decimal, bar)
    raw_close = positive_decimal(quote[0])
    if not all((high, low, close, volume, raw_close)) or not low <= close <= high or abs(close - raw_close) > Decimal('.01'):
        return 'unavailable', None
    if high == low == close and (previous_adjusted is None or price < previous_adjusted):
        return 'exit_locked', None
    return 'simulated', price


def next_open(bar, quote, previous_adjusted, exit_adjusted, index_open, index_close):
    if not exit_adjusted or not index_open or not index_close:
        return 'unavailable', None
    state, opening = opening_fill(bar, quote, previous_adjusted)
    if state != 'simulated':
        return state, None
    result = (exit_adjusted / opening - index_close / index_open) * 100 - ROUND_TRIP_COST_PCT
    return 'simulated', float(result)


def adjusted_close(quote):
    close, amount, factor = map(positive_decimal, quote)
    return close * factor if close and amount and factor else None


def execution_path(entry, exit_bar, quotes, signal_price, index_open, index_close):
    """A next-open entry and T+3 closing exit with observable quotes on the path."""
    prices = [adjusted_close(quote) for quote in quotes]
    state, excess = next_open(entry, quotes[0], signal_price, prices[-1], index_open, index_close)
    if state != 'simulated':
        return state, None, None
    if not all(prices):
        return 'unavailable', None, None
    exit_state, _ = closing_fill(exit_bar, quotes[-1], prices[-2])
    if exit_state != 'simulated':
        return exit_state, None, None
    peak = positive_decimal(entry[0]) * positive_decimal(quotes[0][2])
    drawdown = Decimal(0)
    for price in prices:
        peak = max(peak, price)
        drawdown = min(drawdown, 100 * (price / peak - 1))
    if not isfinite(excess):
        return 'unavailable', None, None
    return 'simulated', excess, float(drawdown)


def empty_execution():
    return dict.fromkeys(('simulated', 'unavailable', 'locked', 'exit_locked', 'close_sum', 'open_sum', 'drawdown_sum'), 0)


def record_execution(record, outcome, close_excess=None):
    state, excess, drawdown = outcome
    if state == 'simulated' and (close_excess is None or not isfinite(close_excess)):
        state = 'unavailable'
    record[state] += 1
    if state == 'simulated':
        record['open_sum'] += excess
        record['close_sum'] += close_excess
        record['drawdown_sum'] += drawdown


def summarize_execution(reports):
    reports = [row for row in reports if 'execution' in row]
    if not reports:
        return None
    records = [row['execution'] for row in reports]
    paired = [row for row in records if row['simulated']]
    return {
        'days': len(paired), 'picked': sum(row['picked'] for row in reports),
        **{key: sum(row.get(key, 0) for row in records) for key in ('simulated', 'locked', 'exit_locked', 'unavailable')},
        'gross_close_excess_pct': mean(row['close_sum'] / row['simulated'] for row in paired) if paired else None,
        'net_open_excess_pct': mean(row['open_sum'] / row['simulated'] for row in paired) if paired else None,
        'drawdown_pct': mean(row.get('drawdown_sum', 0) / row['simulated'] for row in paired) if paired else None,
        'cost_pct': float(ROUND_TRIP_COST_PCT),
    }

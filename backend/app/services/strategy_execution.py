"""Compare close-signal returns and an indicative next-session open fill."""
from datetime import datetime, time
from decimal import Decimal
from statistics import mean

from sqlmodel import select

from ..models import Bar, IndexDaily
from .price_basis import positive_decimal
from .review_records import chunks


ROUND_TRIP_COST_PCT = Decimal('.25')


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


def next_open(bar, quote, previous_adjusted, exit_adjusted, index_open, index_close):
    if bar is None or not previous_adjusted or not exit_adjusted or not index_open or not index_close:
        return 'unavailable', None
    opening, high, low, close, volume = map(positive_decimal, bar)
    quote_close, amount, factor = map(positive_decimal, quote)
    if not all((opening, high, low, close, volume, quote_close, amount, factor)):
        return 'unavailable', None
    if not low <= opening <= high or abs(close - quote_close) > Decimal('.01'):
        return 'unavailable', None
    if opening == high == low and opening * factor > previous_adjusted:
        return 'locked', None
    result = (exit_adjusted / (opening * factor) - index_close / index_open) * 100 - ROUND_TRIP_COST_PCT
    return 'simulated', float(result)


def summarize_execution(reports):
    reports = [row for row in reports if 'execution' in row]
    if not reports:
        return None
    records = [row['execution'] for row in reports]
    paired = [row for row in records if row['simulated']]
    return {
        'days': len(paired), 'picked': sum(row['picked'] for row in reports),
        **{key: sum(row[key] for row in records) for key in ('simulated', 'locked', 'unavailable')},
        'gross_close_excess_pct': mean(row['close_sum'] / row['simulated'] for row in paired) if paired else None,
        'net_open_excess_pct': mean(row['open_sum'] / row['simulated'] for row in paired) if paired else None,
        'cost_pct': float(ROUND_TRIP_COST_PCT),
    }

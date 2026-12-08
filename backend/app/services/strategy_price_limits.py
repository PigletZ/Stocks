"""Local cache of the source-provided raw daily stock price limits."""
import re
from datetime import timedelta
from math import isnan

from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import select

from ..config import settings
from ..models import StrategyPriceLimit
from .etf_service import EtfService
from .holding_scope import SH, utc
from .job_monitor import record_progress, tracked_job
from .price_basis import positive_decimal
from .review_records import chunks
from .runtime_state import utc_now
from .tushare_client import TushareClient, TushareError


def daily_limits(session, days, codes=None):
    if not days:
        return {}
    query = select(StrategyPriceLimit.stock_code, StrategyPriceLimit.trade_date,
                   StrategyPriceLimit.upper_price, StrategyPriceLimit.lower_price
                   ).where(StrategyPriceLimit.trade_date.in_(days))
    batches = (query,) if codes is None else (query.where(StrategyPriceLimit.stock_code.in_(batch))
                                             for batch in chunks(sorted(codes), size=300))
    limits = {}
    for statement in batches:
        for code, day, upper, lower in session.exec(statement):
            high, low = positive_decimal(upper), positive_decimal(lower)
            if high and low and high > low:
                limits[code, day] = (high, low)
    return limits


def normalized_limits(frame, day):
    expected = day.strftime('%Y%m%d')
    rows = {}
    for row in frame.to_dict(orient='records'):
        code = row.get('ts_code')
        upper, lower = positive_decimal(row.get('up_limit')), positive_decimal(row.get('down_limit'))
        if not isinstance(code, str) or not re.fullmatch(r'\d{6}\.(SH|SZ)', code):
            continue
        if str(row.get('trade_date')) != expected or not upper or not lower or upper <= lower:
            continue
        code = code[:6]
        prices = (upper, lower)
        if code in rows and prices != rows[code]:
            raise ValueError('同日涨跌停价格出现冲突')
        rows[code] = prices
    return rows


def full_day_suspensions(day):
    """Use positive evidence of a full-day halt to resolve a missing daily bar."""
    source = TushareClient(settings.tushare_token, timeout=10)
    expected = day.strftime('%Y%m%d')
    try:
        frame = source.suspend_d(trade_date=expected, suspend_type='S',
                                 fields='ts_code,trade_date,suspend_type,suspend_timing')
    except TushareError:
        return set()
    result = set()
    for row in frame.to_dict(orient='records'):
        code = row.get('ts_code')
        timing = row.get('suspend_timing')
        if (isinstance(code, str) and re.fullmatch(r'\d{6}\.(SH|SZ)', code)
                and str(row.get('trade_date')) == expected and row.get('suspend_type') == 'S'
                and (timing is None or isinstance(timing, str) and not timing.strip()
                     or isinstance(timing, float) and isnan(timing))):
            result.add(code[:6])
    return result


@tracked_job('strategy-price-limits')
def refresh_limits(session, *, now=None, days=None):
    local = utc(now or utc_now()).astimezone(SH)
    today = local.date()
    if days is None:
        calendar = EtfService().cached_trade_dates(today - timedelta(days=20), today)
        if calendar is None:
            return
        days = sorted({day for day in calendar[0] if day < today or local.hour >= 15})[-4:]
    source = TushareClient(settings.tushare_token, timeout=6)
    for day in sorted(set(days), reverse=True):
        if day > today or day == today and local.hour < 15:
            continue
        count = session.exec(select(func.count()).select_from(StrategyPriceLimit)
                             .where(StrategyPriceLimit.trade_date == day)).one()
        # Completed full-market batches need no repeated call on the same session.
        if count >= 2500:
            continue
        try:
            data = source.stk_limit(trade_date=day.strftime('%Y%m%d'), fields='trade_date,ts_code,up_limit,down_limit')
            rows = normalized_limits(data, day)
        except (TushareError, ValueError) as error:
            record_progress(deferred=1, message=f'{day} 涨跌停价待核对：{error}')
            break
        if not rows:
            record_progress(deferred=1, message=f'{day} 暂无有效涨跌停价')
            continue
        statement = insert(StrategyPriceLimit)
        session.execute(statement.on_conflict_do_nothing(index_elements=['trade_date', 'stock_code']), [
            {'trade_date': day, 'stock_code': code, 'upper_price': str(upper), 'lower_price': str(lower)}
            for code, (upper, lower) in rows.items()
        ])
        session.commit()
        record_progress(succeeded=1, written_rows=len(rows), message=f'{day} 核对涨跌停价 {len(rows)} 只')

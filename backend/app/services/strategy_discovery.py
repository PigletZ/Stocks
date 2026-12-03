"""收盘策略，只使用已核对交易日与本机日线、复权因子。"""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, DecimalException
from math import isfinite
from statistics import median

from sqlalchemy import and_, func
from sqlmodel import select

from ..models import Stock, StockAdjustmentFactor, StockDailyQuote, WatchlistItem
from .etf_service import EtfService
from .holding_scope import SH, utc
from .price_basis import positive_decimal
from .review_records import chunks
from .runtime_state import utc_now
from .stock_filters import is_delisted_stock, is_main_board, is_new_stock, is_st_stock


STRATEGY = 'volume_price_strength'
RULES = {
    'history_days': 20,
    'breakout_days': 10,
    'amount_days': 10,
    'min_change_pct': 2,
    'max_change_pct': 7,
    'min_amount': 100_000_000,
    'min_amount_multiple': 1.5,
    'max_average_distance_pct': 12,
}
PAGE_SIZE = 20


def _universe(session, day):
    stocks = session.exec(select(Stock).where(Stock.exchange.in_(('SH', 'SZ')))).all()
    return {
        stock.code: stock for stock in stocks
        if is_main_board(stock.code) and not is_st_stock(stock.name)
        and not is_delisted_stock(stock.name) and not is_new_stock(stock.list_date, day)
    }


def _history(session, codes, days):
    quote, factor = StockDailyQuote, StockAdjustmentFactor
    result = defaultdict(dict)
    for batch in chunks(sorted(codes), size=300):
        rows = session.exec(select(
            quote.stock_code, quote.trade_date, quote.close, quote.amount, factor.factor
        ).outerjoin(factor, and_(factor.stock_code == quote.stock_code, factor.trade_date == quote.trade_date))
            .where(quote.stock_code.in_(batch), quote.trade_date.in_(days))).all()
        for code, day, close, amount, factor_value in rows:
            result[code][day] = (close, amount, factor_value)
    return result


def _metrics(rows, days):
    """每个基准日都有报价和因子；近十日量能取成交额中位数。"""
    prices, turnover = [], []
    try:
        for day in days:
            close_value, amount_value, factor_value = rows.get(day, (None, None, None))
            close, factor = positive_decimal(close_value), positive_decimal(factor_value)
            if close is None or factor is None:
                return None
            prices.append(close * factor)
            turnover.append(positive_decimal(amount_value))
        baseline_amounts = turnover[-RULES['amount_days']-1:-1]
        if turnover[-1] is None or any(amount is None for amount in baseline_amounts):
            return None
        last, previous = prices[-1], prices[-2]
        high = max(prices[-RULES['breakout_days']-1:-1])
        average = sum(prices[:-1]) / len(prices[:-1])
        typical_amount = median(baseline_amounts)
        result = {
            'close': float(rows[days[-1]][0]),
            'daily_change_pct': (last / previous - 1) * 100,
            'breakout_pct': (last / high - 1) * 100,
            'breakout_level': high / factor,
            'average_distance_pct': (last / average - 1) * 100,
            'amount': turnover[-1],
            'typical_amount': typical_amount,
            'amount_multiple': turnover[-1] / typical_amount,
        }
        return result if all(isfinite(float(value)) for value in result.values()) else None
    except (DecimalException, OverflowError):
        return None


def _matches(metrics):
    return (
        RULES['min_change_pct'] <= metrics['daily_change_pct'] <= RULES['max_change_pct']
        and metrics['breakout_pct'] > 0
        and 0 <= metrics['average_distance_pct'] <= RULES['max_average_distance_pct']
        and metrics['amount_multiple'] >= Decimal(str(RULES['min_amount_multiple']))
    )


def discover(session, target=None, page=1, now=None, calendar=None):
    local = utc(now or utc_now()).astimezone(SH)
    today = local.date()
    if target and (target > today or target < date(2000, 1, 1)):
        raise ValueError('请选择有效的历史交易日')
    end = target or today
    calendar = calendar or EtfService().cached_trade_dates
    result = {
        'strategy': STRATEGY, 'rule_version': 1, 'status': 'calendar_missing', 'rules': RULES,
        'date': str(target) if target else None, 'latest_closed': None, 'latest_available': None,
        'target': str(target) if target else None, 'dates': [], 'page': 1, 'pages': 1,
        'total': None, 'items': [], 'coverage': None,
    }
    cached = calendar(end - timedelta(days=65), end)
    if cached is None:
        return result

    official = sorted(day for day in set(cached[0]) if day <= end)
    closed = [day for day in official if day < today or local.hour >= 15]
    result['dates'] = [str(day) for day in reversed(closed[-25:])]
    if closed:
        result['latest_closed'] = str(closed[-1])
    if not closed:
        result['status'] = 'window_missing'
        return result

    quote = StockDailyQuote
    available = session.exec(select(func.max(quote.trade_date)).where(quote.trade_date.in_(closed))).one()
    result['latest_available'] = str(available) if available else None
    if target and target not in closed:
        result['status'] = 'session_open' if target in official else 'non_trading_day'
        return result

    selected = target or available or closed[-1]
    result['date'] = str(selected)
    window_size = RULES['history_days'] + 1
    window = [day for day in closed if day <= selected][-window_size:]
    if len(window) != window_size:
        result['status'] = 'window_missing'
        return result

    stocks = _universe(session, selected)
    rows = session.exec(select(quote.stock_code, quote.close, quote.amount).where(quote.trade_date == selected)).all()
    quoted, liquid = set(), set()
    for code, close, amount in rows:
        valid_amount = positive_decimal(amount)
        if code in stocks and positive_decimal(close) is not None and valid_amount is not None:
            quoted.add(code)
            if valid_amount >= RULES['min_amount']:
                liquid.add(code)

    coverage = {'universe': len(stocks), 'quoted': len(quoted), 'liquid': len(liquid), 'evaluated': 0,
                'window_start': str(window[0]), 'window_end': str(selected)}
    result['coverage'] = coverage
    if not quoted:
        result['status'] = 'quotes_missing'
        return result

    history = _history(session, liquid, window)
    matches = []
    for code in liquid:
        metrics = _metrics(history.get(code, {}), window)
        if metrics is None:
            continue
        coverage['evaluated'] += 1
        if _matches(metrics):
            matches.append((code, metrics))

    if liquid and not coverage['evaluated']:
        result['status'] = 'history_missing'
        return result

    matches.sort(key=lambda pair: (-pair[1]['amount_multiple'], -pair[1]['breakout_pct'], pair[0]))
    total = len(matches)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    start = (page - 1) * PAGE_SIZE
    current = matches[start:start + PAGE_SIZE]
    watched = set(session.exec(select(WatchlistItem.stock_code).where(
        WatchlistItem.stock_code.in_([code for code, _ in current]))).all()) if current else set()
    result.update(status='ready', page=page, pages=pages, total=total, items=[
        {'code': code, 'name': stocks[code].name, 'industry': stocks[code].industry,
         'watched': code in watched, 'rank': start + index,
         **{key: float(value) for key, value in metrics.items()}}
        for index, (code, metrics) in enumerate(current, 1)
    ])
    return result

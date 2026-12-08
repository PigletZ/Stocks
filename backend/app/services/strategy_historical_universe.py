"""Cache Tushare's dated listing and risk-status evidence for calibration."""
import json
import re
from datetime import datetime

from sqlmodel import select

from ..config import settings
from ..models import StockDailyQuote, StrategyUniverseDay
from .job_monitor import record_progress
from .stock_filters import is_delisted_stock, is_main_board, is_new_stock, is_st_stock
from .tushare_client import TushareClient, TushareError


def parse_universe(frame, day):
    expected = day.strftime('%Y%m%d')
    listed = {}
    if len(frame) >= 7000:
        raise ValueError('历史股票名单可能被截断')
    for row in frame.to_dict(orient='records'):
        ts_code, name = row.get('ts_code'), row.get('name')
        if not isinstance(ts_code, str) or not re.fullmatch(r'\d{6}\.(SH|SZ)', ts_code):
            continue
        code, exchange = ts_code.split('.')
        if not is_main_board(code):
            continue
        if str(row.get('trade_date')) != expected:
            raise ValueError('历史股票名单日期与请求不一致')
        if not isinstance(name, str) or not name.strip():
            continue
        try:
            first = datetime.strptime(str(row.get('list_date')), '%Y%m%d').date()
        except ValueError:
            continue
        if first > day:
            continue
        member = (exchange, name, first)
        if code in listed and listed[code] != member:
            raise ValueError('历史股票名单有冲突的股票状态')
        listed[code] = member
    eligible = {code: exchange for code, (exchange, name, first) in listed.items()
                if not is_st_stock(name) and not is_delisted_stock(name) and not is_new_stock(first, day)}
    return set(listed), eligible


def historical_universes(session, days):
    return {day: json.loads(payload)['members'] for day, payload in session.exec(
        select(StrategyUniverseDay.trade_date, StrategyUniverseDay.payload_json)
        .where(StrategyUniverseDay.trade_date.in_(days)))}


def refresh_universes(session, days):
    cached = historical_universes(session, days)
    source = TushareClient(settings.tushare_token, timeout=6)
    for day in sorted(set(days) - cached.keys(), reverse=True):
        try:
            frame = source.bak_basic(trade_date=day.strftime('%Y%m%d'), fields='trade_date,ts_code,name,list_date')
            listed, eligible = parse_universe(frame, day)
        except (TushareError, ValueError) as error:
            record_progress(deferred=1, message=f'{day} 历史股票池待核对：{error}')
            break
        quoted = {code for code in session.exec(select(StockDailyQuote.stock_code).where(
            StockDailyQuote.trade_date == day, StockDailyQuote.close > 0, StockDailyQuote.amount > 0)) if is_main_board(code)}
        if not eligible or not quoted or len(quoted & listed) < .95 * len(quoted):
            record_progress(deferred=1, message=f'{day} 历史名单覆盖不足')
            continue
        session.add(StrategyUniverseDay(trade_date=day, payload_json=json.dumps(
            {'source': 'bak_basic', 'members': eligible, 'quoted': len(quoted),
             'matched': len(quoted & listed)}, sort_keys=True)))
        session.commit()
        record_progress(succeeded=1, written_rows=len(eligible), message=f'{day} 已核对历史股票池')

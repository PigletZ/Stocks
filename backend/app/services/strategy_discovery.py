"""收盘策略，只使用已核对交易日与本机日线、复权因子。"""
import json
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, DecimalException
from math import isfinite
from statistics import median

from sqlalchemy import and_, func
from sqlmodel import select

from ..models import Stock, StockAdjustmentFactor, StockDailyQuote, StrategyShortSnapshot, WatchlistItem
from .etf_service import EtfService
from .holding_scope import SH, utc
from .price_basis import positive_decimal
from .review_records import chunks
from .runtime_state import utc_now
from .stock_filters import is_cyb, is_delisted_stock, is_kcb, is_main_board, is_new_stock, is_st_stock
from .strategy_index_confirmation import INDEX_RULES, confirmation, index_contexts, review_indices
from .strategy_rules import DEFAULT_RULES as RULES, as_of, compile_rules, timeline, version_view


STRATEGY = 'volume_price_strength'
PAGE_SIZE = 20
PEER_BOARDS = ('chinext', 'star', 'beijing')
PEER_MIN_AMOUNT = 30_000_000
VIEWS = ('candidate', 'near', 'extended')
DIAGNOSIS_DAYS = 10


def candidate_rank(code, metrics):
    return -metrics['amount_multiple'], -metrics['breakout_pct'], code


def _pool_issue(stock, day):
    if stock.exchange not in ('SH', 'SZ') or not is_main_board(stock.code):
        return '当前候选范围为沪深主板'
    if is_st_stock(stock.name) or is_delisted_stock(stock.name):
        return '当前名称显示为 ST 或退市股票'
    if is_new_stock(stock.list_date, day):
        return '上市未满一年或上市日期未知'
    return None


def _universe(session, day):
    stocks = session.exec(select(Stock).where(Stock.exchange.in_(('SH', 'SZ')))).all()
    return {stock.code: stock for stock in stocks if _pool_issue(stock, day) is None}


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


def _checks(metrics, rules=RULES):
    return {
        'daily_change': rules['min_change_pct'] <= metrics['daily_change_pct'] <= rules['max_change_pct'],
        'breakout': metrics['breakout_pct'] > 0,
        'amount': metrics['amount'] >= rules['min_amount'],
        'relative_amount': metrics['amount_multiple'] >= Decimal(str(rules['min_amount_multiple'])),
        'average_distance': 0 <= metrics['average_distance_pct'] <= rules['max_average_distance_pct'],
    }


def _classification(metrics, checks, rules=RULES):
    if all(checks.values()):
        return 'candidate'
    if not (checks['breakout'] and checks['amount'] and checks['relative_amount']):
        return 'not_matched'
    if checks['average_distance'] and Decimal(str(rules['near_min_change_pct'])) <= metrics['daily_change_pct'] < rules['min_change_pct']:
        return 'near'
    if checks['daily_change'] and metrics['average_distance_pct'] > rules['max_average_distance_pct']:
        return 'extended'
    return 'not_matched'


def _industry(value):
    name = (value or '').strip()
    return name if name.lower() not in ('', 'none', 'nan', '未知', '未分类', '--') else None


def _peer_board(stock):
    if stock.exchange == 'SZ' and is_cyb(stock.code):
        return 'chinext'
    if stock.exchange == 'SH' and (is_kcb(stock.code) or stock.code.startswith('689')):
        return 'star'
    if stock.exchange == 'BJ':
        return 'beijing'
    return None


def _peer_evidence(session, industries, window, market_context):
    """只核对当页候选行业，示例来自同一个交易日。"""
    if not industries:
        return {}
    days = window[-(max(RULES['breakout_days'], RULES['amount_days']) + 1):]
    groups = {
        industry: {board: {'board': board, 'pool': 0, 'evaluated': 0, 'matches': 0, 'examples': []}
                   for board in PEER_BOARDS}
        for industry in industries
    }
    peers = {}
    for stock in session.exec(select(Stock).where(func.trim(Stock.industry).in_(industries))).all():
        board = _peer_board(stock)
        if board is None or is_st_stock(stock.name) or is_delisted_stock(stock.name):
            continue
        if not stock.list_date or stock.list_date > days[0]:
            continue
        group = groups[_industry(stock.industry)][board]
        group['pool'] += 1
        peers[stock.code] = (stock, group)

    history = _history(session, peers, days)
    for code, (stock, group) in peers.items():
        metrics = _metrics(history.get(code, {}), days)
        if metrics is None:
            continue
        group['evaluated'] += 1
        if (metrics['daily_change_pct'] >= RULES['min_change_pct'] and metrics['breakout_pct'] > 0
                and metrics['amount'] >= PEER_MIN_AMOUNT
                and metrics['amount_multiple'] >= Decimal(str(RULES['min_amount_multiple']))):
            group['matches'] += 1
            group['examples'].append({
                'code': code, 'name': stock.name, 'daily_change_pct': float(metrics['daily_change_pct']),
                'amount_multiple': float(metrics['amount_multiple']), 'amount': float(metrics['amount']),
                'index_confirmation': confirmation(market_context[group['board']], metrics['daily_change_pct']),
            })

    for boards in groups.values():
        for group in boards.values():
            group['examples'].sort(key=lambda row: (-row['amount_multiple'], -row['daily_change_pct'], row['code']))
            group['examples'] = group['examples'][:3]
    return {industry: list(boards.values()) for industry, boards in groups.items()}


def _selection(session, target, now, calendar, *, history_days=RULES['history_days']):
    local = utc(now or utc_now()).astimezone(SH)
    today = local.date()
    if target and (target > today or target < date(2000, 1, 1)):
        raise ValueError('请选择有效的历史交易日')
    end = target or today
    calendar = calendar or EtfService().cached_trade_dates
    result = {
        'status': 'calendar_missing',
        'date': str(target) if target else None, 'latest_closed': None, 'latest_available': None,
        'target': str(target) if target else None, 'dates': [],
    }
    cached = calendar(end - timedelta(days=65), end)
    if cached is None:
        return result, []

    official = sorted(day for day in set(cached[0]) if day <= end)
    closed = [day for day in official if day < today or local.hour >= 15]
    result['dates'] = [str(day) for day in reversed(closed[-25:])]
    if closed:
        result['latest_closed'] = str(closed[-1])
    if not closed:
        result['status'] = 'window_missing'
        return result, []

    quote = StockDailyQuote
    available = session.exec(select(func.max(quote.trade_date)).where(quote.trade_date.in_(closed))).one()
    result['latest_available'] = str(available) if available else None
    if target and target not in closed:
        result['status'] = 'session_open' if target in official else 'non_trading_day'
        return result, []

    selected = target or available or closed[-1]
    result['date'] = str(selected)
    sessions = [day for day in closed if day <= selected]
    result['status'] = 'ready' if len(sessions) > history_days else 'window_missing'
    return result, sessions


def archived_page(session, record, page, calendar=None):
    payload = json.loads(record.payload_json)
    pages = max(1, (len(payload['items']) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    start = (page - 1) * PAGE_SIZE
    rows = payload['items'][start:start + PAGE_SIZE]
    review_indices(session, record.trade_date, rows, calendar or EtfService().cached_trade_dates,
                   payload.get('index_rules'))
    watched = set(session.exec(select(WatchlistItem.stock_code).where(
        WatchlistItem.stock_code.in_([row['code'] for row in rows])))) if rows else set()
    return {**payload, 'page': page, 'pages': pages, 'snapshot_at': utc(record.captured_at).isoformat(),
            'items': [{**row, 'watched': row['code'] in watched} for row in rows]}


def discover(session, target=None, page=1, now=None, calendar=None, view='candidate', *, capture=False):
    selection, sessions = _selection(session, target, now, calendar)
    result = {
        **selection, 'strategy': STRATEGY, 'rule_version': 1, 'rules': RULES, 'view': view,
        'page': 1, 'pages': 1, 'total': None, 'counts': None, 'items': [], 'coverage': None,
        'peer_min_amount': PEER_MIN_AMOUNT, 'index_rules': INDEX_RULES,
    }
    archive_day = target or (date.fromisoformat(selection['date']) if selection['date'] else None)
    if view == 'candidate' and not capture and archive_day:
        archive = session.get(StrategyShortSnapshot, archive_day)
        if archive is not None:
            return {**result, **archived_page(session, archive, page, calendar),
                    'dates': selection['dates'], 'latest_closed': selection['latest_closed'],
                    'latest_available': selection['latest_available']}
    if selection['status'] != 'ready':
        return result

    selected = sessions[-1]
    active = version_view(as_of(timeline(session), selected))
    rules = compile_rules(active['parameters'])
    result.update(rules=rules, rule_version=active['version'])
    window = sessions[-(RULES['history_days'] + 1):]
    quote = StockDailyQuote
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
    groups = {key: [] for key in VIEWS}
    for code in liquid:
        metrics = _metrics(history.get(code, {}), window)
        if metrics is None:
            continue
        coverage['evaluated'] += 1
        classification = _classification(metrics, _checks(metrics, rules), rules)
        if classification in groups:
            groups[classification].append((code, metrics))

    if liquid and not coverage['evaluated']:
        result['status'] = 'history_missing'
        return result

    matches = groups[view]
    matches.sort(key=lambda pair: candidate_rank(*pair))
    total = len(matches)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    start = (page - 1) * PAGE_SIZE
    current = matches if capture else matches[start:start + PAGE_SIZE]
    watched = set(session.exec(select(WatchlistItem.stock_code).where(
        WatchlistItem.stock_code.in_([code for code, _ in current]))).all()) if current and not capture else set()
    industries = {_industry(stocks[code].industry) for code, _ in current} - {None}
    market_context = index_contexts(session, window) if current else {}
    evidence = _peer_evidence(session, industries, window, market_context)
    result.update(status='ready', page=page, pages=pages, total=total,
                  counts={key: len(items) for key, items in groups.items()}, items=[
        {'code': code, 'name': stocks[code].name, 'industry': stocks[code].industry,
         'watched': code in watched, 'rank': start + index,
         'peer_evidence': evidence.get(_industry(stocks[code].industry)),
         'index_confirmation': confirmation(market_context[stocks[code].exchange], metrics['daily_change_pct']),
         **{key: float(value) for key, value in metrics.items()}}
        for index, (code, metrics) in enumerate(current, 1)
    ])
    return result


def diagnose(session, code, target=None, now=None, calendar=None):
    stock = session.exec(select(Stock).where(Stock.code == code)).first()
    if stock is None:
        return None
    selection, sessions = _selection(session, target, now, calendar)
    result = {
        **selection, 'stock': {'code': stock.code, 'name': stock.name, 'industry': stock.industry},
        'rules': RULES, 'history': [], 'index_confirmation': None,
    }
    if selection['status'] != 'ready':
        return result

    width = RULES['history_days'] + 1
    dates = sessions[-(width + DIAGNOSIS_DAYS - 1):]
    quotes = _history(session, [stock.code], dates).get(stock.code, {})
    versions = timeline(session)
    for end in reversed(range(max(0, len(dates) - DIAGNOSIS_DAYS), len(dates))):
        day = dates[end]
        issue = _pool_issue(stock, day)
        version = version_view(as_of(versions, day))
        rules = compile_rules(version['parameters'])
        row = {'date': str(day), 'state': 'data_missing', 'scope_issue': issue, 'metrics': None, 'checks': None,
               'rules': rules, 'rule_version': version['version']}
        window = dates[max(0, end - width + 1):end + 1]
        metrics = _metrics(quotes, window) if len(window) == width else None
        if metrics is not None:
            checks = _checks(metrics, rules)
            row.update(state=_classification(metrics, checks, rules), checks=checks,
                       metrics={key: float(value) for key, value in metrics.items()})
            if end == len(dates) - 1 and stock.exchange in ('SH', 'SZ'):
                context = index_contexts(session, window)[stock.exchange]
                result['index_confirmation'] = confirmation(context, metrics['daily_change_pct'])
        if issue:
            row['state'] = 'out_of_universe'
        result['history'].append(row)
    return result

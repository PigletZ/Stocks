"""用同日、同市场的收盘指数为策略结果补充走强背景。"""
from collections import defaultdict
from decimal import Decimal
from math import isfinite
from datetime import timedelta

from sqlmodel import select

from ..models import IndexDaily
from .overview_service import OverviewService
from .price_basis import positive_decimal


INDEX_BY_MARKET = {
    'SH': '000001',
    'SZ': '399001',
    'chinext': '399006',
    'star': '000688',
    'beijing': '899050',
}
INDEX_RULES = {'baseline_days': 5, 'min_index_change_pct': 0.3, 'min_excess_pct': 1}


def index_contexts(session, window):
    days = window[-(INDEX_RULES['baseline_days'] + 1):]
    rows = session.exec(select(IndexDaily.code, IndexDaily.trade_date, IndexDaily.close).where(
        IndexDaily.code.in_(INDEX_BY_MARKET.values()), IndexDaily.trade_date.in_(days)
    )).all()
    prices = defaultdict(dict)
    for code, day, close in rows:
        value = positive_decimal(close)
        if value is not None:
            prices[code][day] = value

    contexts = {}
    for market, code in INDEX_BY_MARKET.items():
        history = prices[code]
        current = history.get(days[-1])
        previous = history.get(days[-2])
        baseline = [history.get(day) for day in days[:-1]]
        move = (current / previous - 1) * 100 if current and previous else None
        mean = sum(baseline) / len(baseline) if all(baseline) else None
        distance = (current / mean - 1) * 100 if current and mean else None
        contexts[market] = {
            'code': code, 'name': OverviewService.INDEX_CODES[code], 'date': str(days[-1]),
            'valid_days': len(history), 'required_days': len(days),
            'change_pct': move if move is not None and isfinite(float(move)) else None,
            'average_distance_pct': distance if distance is not None and isfinite(float(distance)) else None,
        }
    return contexts


def confirmation(context, stock_change):
    move = context['change_pct']
    distance = context['average_distance_pct']
    excess = stock_change - move if move is not None else None
    status = 'unknown'
    if move is not None and distance is not None:
        aligned = (move >= Decimal(str(INDEX_RULES['min_index_change_pct']))
                   and distance > 0 and excess >= INDEX_RULES['min_excess_pct'])
        status = 'aligned' if aligned else 'inactive'
    return {
        **context, 'status': status,
        'change_pct': float(move) if move is not None else None,
        'average_distance_pct': float(distance) if distance is not None else None,
        'excess_pct': float(excess) if excess is not None else None,
    }


def review_indices(session, day, rows, calendar, rules):
    """Enrich a deserialized copy. Only use the signal day's prior official sessions."""
    targets = list(rows)
    for row in rows:
        for peer in row.get('peer_evidence') or []:
            targets.extend(peer.get('examples', []))
    missing = [r for r in targets if r.get('index_confirmation', {}).get('status') == 'unknown'
               and r.get('daily_change_pct') is not None]
    if not missing or rules != INDEX_RULES:
        return
    cached = calendar(day - timedelta(days=35), day)
    days = sorted({d for d in cached[0] if d <= day}) if cached else []
    if len(days) < INDEX_RULES['baseline_days'] + 1 or days[-1] != day:
        return
    by_code = {c['code']: c for c in index_contexts(session, days).values()}
    for row in missing:
        old = row['index_confirmation']
        context = by_code.get(old['code'])
        if not context or old.get('date') != str(day):
            continue
        new = confirmation(context, Decimal(str(row['daily_change_pct'])))
        if new['status'] != 'unknown':
            row['index_confirmation'] = {**new, 'rechecked': True, 'original': old}

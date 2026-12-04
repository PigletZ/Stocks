"""Track peer-relative valuation recovery from archived closing snapshots."""
import json
from collections import defaultdict
from datetime import timedelta
from math import isfinite
from statistics import mean, median

from sqlalchemy import func
from sqlmodel import select

from ..models import StrategyValueSnapshot
from .etf_service import EtfService
from .price_basis import positive_decimal
from .strategy_discovery import _history


LOOKBACK = 3
MIN_PEERS = 5
MIN_EXCESS = .015
MIN_DISCOUNT_NARROWING = .02
MIN_CONTROL = 3
FOLLOW_DAYS = 110
HORIZONS = (20, 60)


def adjusted_paths(session, codes, days):
    paths = defaultdict(dict)
    for code, rows in _history(session, codes, days).items():
        for day, (close, amount, factor) in rows.items():
            price, multiplier = positive_decimal(close), positive_decimal(factor)
            if price and multiplier and positive_decimal(amount):
                adjusted = float(price * multiplier)
                if isfinite(adjusted) and adjusted > 0:
                    paths[code][day] = adjusted
    return paths


def repair_evidence(code, prior_basis, basis, peer_codes, paths, days):
    before, after = prior_basis.get(code), basis.get(code)
    own = paths.get(code, {})
    if not before or not after or before[0] != after[0] or not all(day in own for day in days):
        return None
    peers = [peer for peer in peer_codes if peer != code and all(day in paths.get(peer, {}) for day in days)]
    if len(peers) < MIN_PEERS:
        return None
    first, last = days[0], days[-1]
    peer_start = median(prior_basis[peer][2] for peer in peers)
    peer_end = median(basis[peer][2] for peer in peers)
    own_return = own[last] / own[first] - 1
    peer_return = median(paths[peer][last] / paths[peer][first] - 1 for peer in peers)
    stronger_days = sum(
        own[end] / own[start] > median(paths[peer][end] / paths[peer][start] for peer in peers)
        for start, end in zip(days, days[1:])
    )
    discount_before, discount_now = 1 - before[2] / peer_start, 1 - after[2] / peer_end
    return {
        'from': str(first), 'relative_return': own_return - peer_return, 'stock_return': own_return,
        'peer_return': peer_return, 'stronger_days': stronger_days, 'peer_count': len(peers),
        'peer_pe_before': peer_start, 'peer_pe_now': peer_end,
        'discount_before': discount_before, 'discount_now': discount_now,
        'discount_narrowing': discount_before - discount_now,
        'price_contribution': before[2] / peer_start * own_return,
        'peer_pe_change': peer_end / peer_start - 1, 'profit_change': after[1] / before[1] - 1,
    }


def build_repair(session, sessions, period, items, quality, basis):
    day = sessions[-1]
    window = sessions[-(LOOKBACK + 1):]
    date_text = str(day)
    table = StrategyValueSnapshot
    records = session.exec(select(
        table.trade_date, func.json_extract(table.payload_json, '$.repair'),
        func.json_extract(table.payload_json, '$.valuation_basis'),
    ).where(table.trade_date.in_(window[:-1]))).all()
    prior = {past: (json.loads(repair), json.loads(prices)) for past, repair, prices in records if repair and prices}
    previous = prior.get(window[-2], ({}, {}))[0] if len(window) > 1 else {}
    latest_tracking = previous
    if not latest_tracking:
        saved = session.exec(select(func.json_extract(table.payload_json, '$.repair')).where(
            table.trade_date < day, table.trade_date >= day - timedelta(days=FOLLOW_DAYS),
            func.json_type(table.payload_json, '$.repair') == 'object',
        ).order_by(table.trade_date.desc()).limit(1)).first()
        latest_tracking = json.loads(saved) if saved else {}
    cutoff = str(day - timedelta(days=FOLLOW_DAYS))
    tracked = {row['code']: row for row in latest_tracking.get('items', [])
               if row['first_signal'] and row['first_signal'] >= cutoff}
    labels = {row['code']: row for row in items}
    entries = {
        code: {**{key: company[key] for key in ('name', 'industry')},
               'entered_on': previous.get('entries', {}).get(code, {}).get('entered_on', date_text)}
        for code, company in labels.items()
    }
    # A stock may leave the value list while its discount is narrowing.
    recent = dict(entries)
    for _, (snapshot, _) in sorted(prior.items(), reverse=True):
        for code, record in snapshot.get('entries', {}).items():
            recent.setdefault(code, record)
    ready = len(window) == LOOKBACK + 1 and all(past in prior for past in window[:-1])
    codes = recent.keys() | tracked.keys()
    repair = {'ready': ready, 'entries': entries, 'items': [], 'evaluated': 0, 'pool': len(codes)}
    if not ready:
        repair['items'] = [{**row, 'status': 'insufficient', 'hit': False, 'evidence': None} for row in tracked.values()]
        return repair
    prior_basis = prior[window[0]][1]
    industry_peers = defaultdict(list)
    for code, (industry, _, _) in prior_basis.items():
        if code in basis and basis[code][0] == industry:
            industry_peers[industry].append(code)
    paths = adjusted_paths(session, set(prior_basis).intersection(basis), window)
    for code in sorted(codes):
        row = tracked.get(code)
        company = quality.get(code) or recent.get(code) or row
        industry = basis[code][0] if code in basis else company['industry']
        evidence = repair_evidence(code, prior_basis, basis, industry_peers[industry], paths, window)
        if evidence is not None:
            repair['evaluated'] += 1
        if evidence is None and not row:
            continue
        narrowing = evidence and evidence['discount_narrowing'] >= MIN_DISCOUNT_NARROWING
        hit = bool(narrowing and code in quality and evidence['profit_change'] >= 0
                   and evidence['price_contribution'] >= MIN_DISCOUNT_NARROWING
                   and evidence['relative_return'] >= MIN_EXCESS and evidence['stronger_days'] >= 2)
        risk = None
        if narrowing and (code not in quality or evidence['profit_change'] < 0):
            risk = 'fundamentals'
        elif narrowing and not hit and evidence['peer_pe_change'] < 0:
            risk = 'peer_decline'
        if not (hit or risk or row):
            continue
        first = row['first_signal'] if row else date_text if hit else None
        confirmed = row['confirmed_on'] if row else None
        if hit and row and previous.get('ready') and row['hit'] and not confirmed:
            confirmed = date_text
        status = ('confirmed' if confirmed else 'started') if hit else (
            'risk' if risk else 'insufficient' if evidence is None else 'tracking')
        current = quality.get(code) or {}
        repair['items'].append({
            'code': code, 'name': company['name'], 'industry': industry, 'report_period': str(period),
            'status': status, 'risk': risk, 'hit': hit, 'first_signal': first, 'confirmed_on': confirmed,
            'entered_on': row['entered_on'] if row else recent[code]['entered_on'],
            'in_value_list': code in labels, 'evidence': evidence, 'control': row['control'] if row else [],
            'cash_coverage': current.get('cash_coverage'), 'adjusted_ttm': current.get('adjusted_ttm'),
            'operating_cash_ttm': current.get('operating_cash_ttm'), 'discount': current.get('discount'),
            'normalized_pe': current.get('normalized_pe'), 'announced_on': current.get('announced_on'),
            'peer_pe': current.get('peer_pe'), 'peer_count': current.get('peer_count'),
        })
    signaled = {row['code'] for row in repair['items'] if row['first_signal']}
    for row in repair['items']:
        if row['first_signal'] == date_text:
            row['control'] = [peer['code'] for peer in items if peer['industry'] == row['industry'] and peer['code'] not in signaled]
    return repair


def path_outcome(prices, days):
    if any(day not in prices for day in days):
        return None
    peak = first = prices[days[0]]
    worst = 0
    for day in days:
        price = prices[day]
        peak = max(price, peak)
        worst = min(worst, price / peak - 1)
    return prices[days[-1]] / first - 1, worst


def repair_outcomes(session, as_of):
    table = StrategyValueSnapshot
    # Evaluate completed early alerts using the original, frozen cohort. Never rerank historical peers.
    start = as_of - timedelta(days=180)
    events = defaultdict(list)
    for day, payload in session.exec(select(table.trade_date, func.json_extract(table.payload_json, '$.repair.items'))
                                     .where(table.trade_date >= start, table.trade_date <= as_of)):
        for row in json.loads(payload) if payload else []:
            if row['first_signal'] == str(day):
                events[day].append(row)
    calendar = EtfService().cached_trade_dates(min(events), as_of) if events else None
    days = sorted(set(calendar[0])) if calendar else []
    positions = {day: pos for pos, day in enumerate(days)}
    codes = {code for rows in events.values() for row in rows for code in (row['code'], *row['control'])}
    prices = adjusted_paths(session, codes, days) if days else {}
    results = []
    for horizon in HORIZONS:
        comparable, pending, unavailable = defaultdict(list), 0, 0
        for day, rows in events.items():
            pos = positions.get(day)
            if pos is None:
                unavailable += len(rows)
            elif pos + horizon >= len(days):
                pending += len(rows)
            else:
                window = days[pos:pos + horizon + 1]
                for row in rows:
                    own = path_outcome(prices.get(row['code'], {}), window)
                    controls = [p for code in row['control'] if (p := path_outcome(prices.get(code, {}), window)) is not None]
                    if own is not None and len(controls) >= MIN_CONTROL and len(controls) >= .8 * len(row['control']):
                        relative = own[0] - median(p[0] for p in controls)
                        comparable[day].append((relative, own[1]))
                    else:
                        unavailable += 1
        pairs = [pair for daily in comparable.values() for pair in daily]
        results.append({
            'horizon': horizon, 'samples': len(pairs), 'days': len(comparable),
            'pending': pending, 'unavailable': unavailable,
            'average_excess': mean(mean(pair[0] for pair in daily) for daily in comparable.values()) if pairs else None,
            'underperformed': sum(relative <= 0 for relative, _ in pairs),
            'average_drawdown': mean(drawdown for _, drawdown in pairs) if pairs else None,
        })
    return results

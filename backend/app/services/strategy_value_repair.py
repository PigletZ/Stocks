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
from .strategy_repair_lifecycle import CLOSED_HISTORY_DAYS, FOLLOW_DAYS, close_repair, compare_fixed_peers, entry_basis
from .strategy_value_execution import MIN_CONTROL, RepairExecution, summarize_fills


LOOKBACK = 3
MIN_PEERS = 5
MIN_EXCESS = .015
MIN_DISCOUNT_NARROWING = .02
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


def build_repair(session, sessions, period, items, quality, basis, *, min_relative_return=MIN_EXCESS, recovered=False,
                 financial_failures=None):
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
            table.trade_date < day,
            func.json_type(table.payload_json, '$.repair') == 'object',
        ).order_by(table.trade_date.desc()).limit(1)).first()
        latest_tracking = json.loads(saved) if saved else {}
    tracked = {row['code']: row for row in latest_tracking.get('items', [])
               if row['first_signal']}
    cutoff = str(day - timedelta(days=CLOSED_HISTORY_DAYS))
    closed = [row for row in latest_tracking.get('closed', []) if row['ended_on'] >= cutoff]
    last_end = {}
    for row in closed:
        last_end[row['code']] = max(row['ended_on'], last_end.get(row['code'], ''))
    labels = {row['code']: row for row in items}
    carried = previous.get('entries', {})
    peers_by_industry = defaultdict(dict)
    for code, (industry, _, pe) in basis.items():
        peers_by_industry[industry][code] = pe
    entries = {}
    for code, company in labels.items():
        earlier = carried.get(code, {})
        if last_end.get(code, '') >= earlier.get('entered_on', date_text):
            earlier = {}
        frozen = earlier.get('entry_basis')
        if not frozen or not frozen.get('peers'):
            peers = {peer: pe for peer, pe in peers_by_industry[company['industry']].items() if peer != code}
            frozen = entry_basis(company, date_text, peers)
        entries[code] = {'name': company['name'], 'industry': company['industry'],
                         'entered_on': earlier.get('entered_on', date_text),
                         'entry_basis': frozen}
    # A stock may leave the value list while its discount is narrowing.
    recent = dict(entries)
    for _, (snapshot, _) in sorted(prior.items(), reverse=True):
        for code, record in snapshot.get('entries', {}).items():
            recent.setdefault(code, record)
    ready = len(window) == LOOKBACK + 1 and all(past in prior for past in window[:-1])
    codes = recent.keys() | tracked.keys()
    repair = {'ready': ready, 'entries': entries, 'items': [], 'closed': closed, 'evaluated': 0, 'pool': len(codes),
              'min_relative_return': min_relative_return}
    if not ready:
        for row in tracked.values():
            former = {**row, 'status': 'insufficient', 'hit': False, 'stalled_days': 0, 'evidence': None, 'fixed_peers': None}
            if not recovered and str(day - timedelta(days=FOLLOW_DAYS)) >= row['first_signal']:
                closed.append({**former, 'ended_on': date_text, 'end_reason': 'expired'})
            else:
                repair['items'].append(former)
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
        fresh_cycle = row is not None or last_end.get(code, '') < str(window[0])
        hit = bool(not recovered and fresh_cycle and narrowing and code in quality and evidence['profit_change'] >= 0
                   and evidence['price_contribution'] >= MIN_DISCOUNT_NARROWING
                   and evidence['relative_return'] >= MIN_EXCESS and evidence['stronger_days'] >= 2)
        risk = None
        financial_failure = (financial_failures or {}).get(code)
        if (row and financial_failure) or (evidence and evidence['profit_change'] < 0 and (row or narrowing)):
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
        frozen = row.get('entry_basis') if row else recent[code].get('entry_basis')
        if current and (not frozen or not frozen.get('peers')):
            peers = {peer: pe for peer, pe in peers_by_industry[industry].items() if peer != code}
            frozen = entry_basis(current, date_text, peers)
        qualified = row.get('notify_eligible', True) if row else bool(hit and evidence['relative_return'] >= min_relative_return)
        risk_on = row.get('risk_on') if row else None
        if not risk_on and first and risk == 'fundamentals' and not recovered:
            risk_on = date_text
        new_row = {
            'code': code, 'name': company['name'], 'industry': industry, 'report_period': str(period),
            'status': status, 'risk': risk, 'hit': hit, 'first_signal': first, 'confirmed_on': confirmed,
            'risk_on': risk_on, 'financial_failure': financial_failure,
            'notify_eligible': qualified,
            'entered_on': row['entered_on'] if row else recent[code]['entered_on'],
            'entry_basis': frozen,
            'in_value_list': code in labels, 'evidence': evidence, 'control': row['control'] if row else [],
            'confirmation_control': row.get('confirmation_control', []) if row else [],
            'cash_coverage': current.get('cash_coverage'), 'adjusted_ttm': current.get('adjusted_ttm'),
            'operating_cash_ttm': current.get('operating_cash_ttm'), 'discount': current.get('discount'),
            'normalized_pe': current.get('normalized_pe'), 'announced_on': current.get('announced_on'),
            'peer_pe': current.get('peer_pe'), 'peer_count': current.get('peer_count'),
        }
        new_row['fixed_peers'] = compare_fixed_peers(new_row['entry_basis'], current, basis)
        reason = close_repair(new_row, row, current, day, consecutive=bool(previous), recovered=recovered)
        if reason:
            closed.append({**new_row, 'ended_on': date_text, 'end_reason': reason})
        else:
            repair['items'].append(new_row)
    updated = [*repair['items'], *(row for row in closed if row['ended_on'] == date_text)]
    signaled = {row['code'] for row in updated if row['first_signal']}
    controls = defaultdict(list)
    for peer in items:
        if peer['code'] not in signaled:
            controls[peer['industry']].append(peer['code'])
    for row in updated:
        if row['first_signal'] == date_text:
            row['control'] = controls[row['industry']]
        if row['confirmed_on'] == date_text:
            row['confirmation_control'] = controls[row['industry']]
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


def collect_outcomes(session, as_of, *, calibration=False, executable=False):
    table = StrategyValueSnapshot
    # Evaluate completed early alerts using the original, frozen cohort. Never rerank historical peers.
    start = as_of - timedelta(days=540 if calibration else 180)
    events = defaultdict(list)
    for day, payload, closed, study in session.exec(select(table.trade_date, func.json_extract(table.payload_json, '$.repair.items'),
                                                   func.json_extract(table.payload_json, '$.repair.closed'),
                                                   func.json_extract(table.payload_json, '$.repair.study_codes'))
                                     .where(table.trade_date >= start, table.trade_date <= as_of)):
        selected = set(json.loads(study)) if study else set()
        rows = json.loads(payload) if payload else []
        rows.extend(row for row in (json.loads(closed) if closed else []) if row['ended_on'] == str(day))
        for row in rows:
            if row['first_signal'] == str(day):
                events[day].append({**row, 'phase': 'started', 'study': row['code'] in selected})
            if not calibration and row.get('confirmed_on') == str(day) and 'confirmation_control' in row:
                events[day].append({**row, 'phase': 'confirmed', 'control': row['confirmation_control'], 'study': False})
    if calibration and (len(events) < 13 or (as_of - min(events)).days < 84):
        return [], []
    calendar = EtfService().cached_trade_dates(min(events), as_of) if events else None
    days = sorted(set(calendar[0])) if calendar else []
    positions = {day: pos for pos, day in enumerate(days)}
    codes = {code for rows in events.values() for row in rows for code in (row['code'], *row['control'])}
    prices = adjusted_paths(session, codes, days) if days else {}
    fills = None
    if executable:
        windows = {(day, days[pos + 1], days[pos + horizon]) for day in events
                   if (pos := positions.get(day)) is not None
                   for horizon in HORIZONS if pos + horizon < len(days)}
        if windows:
            fills = RepairExecution(session, codes, windows)
    outcomes = []
    for horizon in HORIZONS:
        for day, rows in events.items():
            pos = positions.get(day)
            for row in rows:
                result = {'day': day, 'horizon': horizon, 'phase': row['phase'], 'code': row['code'],
                          'study': row['study'], 'threshold': (row.get('evidence') or {}).get('relative_return'),
                          'state': 'unavailable'}
                if pos is not None and pos + horizon >= len(days):
                    result['state'] = 'pending'
                elif pos is not None:
                    window = days[pos:pos + horizon + 1]
                    own = path_outcome(prices.get(row['code'], {}), window)
                    controls = [p for code in row['control'] if (p := path_outcome(prices.get(code, {}), window)) is not None]
                    if own is not None and len(controls) >= MIN_CONTROL and len(controls) >= .8 * len(row['control']):
                        result.update(state='ready', excess=own[0] - median(p[0] for p in controls), drawdown=own[1])
                if executable:
                    state = 'pending' if result['state'] == 'pending' else 'unavailable'
                    result['execution'] = {'state': state}
                    if fills and pos is not None and pos + horizon < len(days):
                        result['execution'] = fills.compare(row['code'], row['control'], (day, days[pos + 1], days[pos + horizon]))
                outcomes.append(result)
    return outcomes, days


def summarize_outcomes(rows):
    daily = defaultdict(list)
    comparable = [row for row in rows if row['state'] == 'ready']
    for row in comparable:
        daily[row['day']].append(row['excess'])
    return {
        'samples': len(comparable), 'days': len(daily),
        'pending': sum(row['state'] == 'pending' for row in rows),
        'unavailable': sum(row['state'] == 'unavailable' for row in rows),
        'average_excess': mean(map(mean, daily.values())) if daily else None,
        'underperformed': sum(row['excess'] <= 0 for row in comparable),
        'average_drawdown': mean(row['drawdown'] for row in comparable) if comparable else None,
    }


def repair_outcomes(session, as_of):
    from .strategy_value_validation import study_verdicts
    rows, _ = collect_outcomes(session, as_of, executable=True)
    verdicts = study_verdicts(session, {(row['day'], row['code']) for row in rows if row['study']})
    results = []
    for horizon in HORIZONS:
        started = [row for row in rows if row['horizon'] == horizon and row['phase'] == 'started']
        confirmed = [row for row in rows if row['horizon'] == horizon and row['phase'] == 'confirmed']
        groups = defaultdict(list)
        for row in started:
            if row['study']:
                verdict, model = verdicts.get((row['day'], row['code']), ('unreviewed', None))
                groups[verdict, model].append(row)
        results.append({
            'horizon': horizon, **summarize_outcomes(started), 'confirmed': summarize_outcomes(confirmed),
            'execution': {'started': summarize_fills(started), 'confirmed': summarize_fills(confirmed)},
            'study': [{'verdict': verdict, 'model': model, **summarize_outcomes(group)}
                      for (verdict, model), group in sorted(groups.items())],
        })
    return results

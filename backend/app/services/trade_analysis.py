"""Personal journal statistics. Read only local, dated market evidence."""
import json
from collections import defaultdict, deque
from datetime import date, datetime, time, timedelta
from statistics import mean

from sqlalchemy import func
from sqlmodel import select

from ..models import HoldingAuditHistory, StockDailyQuote, StrategyShortSnapshot, StrategyValueSnapshot, TradeJournal
from .etf_service import EtfService
from .trade_behaviour import buy_evidence, excursion
from .trade_fees import dec, money, records, state
from .holding_scope import SH, utc
from .journal_service import JournalService
from .price_basis import load_stock_factors, price_change
from .runtime_state import utc_now

HORIZONS = (1, 3, 5, 10)
LIMIT = 200


def local_day(trade):
    return utc(trade.traded_at).astimezone(SH).date()


def matched_sales(trades, selected):
    """Match the whole ledger, retaining only the lots used by the selected exits."""
    lots = defaultdict(deque)
    invalid = set()
    sales = {}
    for row in trades:
        code = row.stock_code
        if row.direction == 'buy':
            lots[code].append([row, row.quantity])
            continue
        needed, parts = row.quantity, []
        while needed > 0 and lots[code]:
            entry, remaining = lots[code][0]
            used = min(needed, remaining)
            parts.append((entry, used))
            needed -= used
            lots[code][0][1] -= used
            if remaining == used:
                lots[code].popleft()
        if needed:
            invalid.add(code)
        if row.id in selected and code not in invalid:
            sales[row.id] = parts
    return sales


def archive(session, model, days, codes):
    if not days:
        return {}
    stamp = model.captured_at if model is StrategyShortSnapshot else model.generated_at
    result = {}
    query = select(model.trade_date, stamp, func.json_extract(model.payload_json, '$.items'),
                   func.json_extract(model.payload_json, '$.recovered')).where(model.trade_date.in_(days))
    query = query.add_columns(func.json_extract(model.payload_json, '$.repair'))
    for day, recorded, items, recovered, repair in session.exec(query):
        if items is not None and not recovered:
            info = json.loads(repair) if repair else {}
            repairs = {r['code']: r.get('status') for r in info.get('items', [])} if info.get('ready') else {}
            result[day] = (utc(recorded), {item['code'] for item in json.loads(items) if item['code'] in codes}, repairs)
    return result


def summary(values):
    known = [v for v in values if v is not None]
    return {'count': len(known), 'total': len(values),
            'mean': round(mean(known), 2) if known else None,
            'positive': sum(v > 0 for v in known)}


def analyze(session, now=None, calendar=None):
    now = utc(now or utc_now())
    local = now.astimezone(SH)
    end = local.date() if local.time() >= time(15) else local.date() - timedelta(days=1)
    trades = session.exec(select(TradeJournal).where(TradeJournal.traded_at <= now.replace(tzinfo=None))
                          .order_by(TradeJournal.traded_at, TradeJournal.id)).all()
    recent = trades[-LIMIT:]
    reviews = session.exec(select(HoldingAuditHistory).where(HoldingAuditHistory.created_at <= now.replace(tzinfo=None))
                           .order_by(HoldingAuditHistory.id.desc()).limit(20)).all()
    if not recent and not reviews:
        return {'total': 0, 'items': [], 'audits': []}
    sales = matched_sales(trades, {row.id for row in recent})
    codes = {row.stock_code for row in recent} | {r.code for r in reviews}
    names = JournalService()._stock_names(session, codes)
    review_days = [utc(r.created_at).astimezone(SH).date() for r in reviews]
    first = min(review_days + [local_day(row) for row in recent[:1]] + [local_day(buy) for parts in sales.values() for buy, _ in parts])
    start = max(first - timedelta(days=30), date(1990, 1, 1))
    calendar = calendar or EtfService().cached_trade_dates
    sessions, missing = [], set()
    for year in range(start.year, local.year + 1):
        cached = calendar(max(start, date(year, 1, 1)), min(local.date(), date(year, 12, 31)))
        if cached is None:
            missing.add(year)
        else:
            sessions.extend(cached[0])
    sessions = sorted(set(sessions))
    indices = {day: i for i, day in enumerate(sessions)}

    def offset(day, distance):
        if day not in indices:
            return None
        i = indices[day] + distance
        if not 0 <= i < len(sessions):
            return None
        other = sessions[i]
        if any(min(day.year, other.year) <= year <= max(day.year, other.year) for year in missing):
            return None
        return other

    quote = StockDailyQuote
    closes = {(code, day): close for code, day, close in session.exec(select(
        quote.stock_code, quote.trade_date, quote.close).where(quote.stock_code.in_(codes),
                                                              quote.trade_date.between(start, end)))}
    factors = load_stock_factors(session, codes, start, local.date())
    signal_days = {offset(local_day(row), -1) for row in recent if row.direction == 'buy'} - {None}
    metadata = records(session)
    describe = buy_evidence(session, trades, signal_days, metadata)
    short = archive(session, StrategyShortSnapshot, signal_days, codes)
    value = archive(session, StrategyValueSnapshot, signal_days, codes)

    def change(code, day, price, target, target_price=None):
        close = closes.get((code, target)) if target_price is None else target_price
        result = price_change(price, close, factors.get((code, day)), factors.get((code, target)))
        return float(result) if result is not None else None

    def membership(lists, day, row):
        entry = lists.get(day)
        if entry and entry[0] <= utc(row.traded_at):
            return row.stock_code in entry[1]
        return None

    def giveback(buy, sell):
        a, b = local_day(buy), local_day(sell)
        if a not in indices or b not in indices or a >= b or any(a.year <= y <= b.year for y in missing):
            return None
        path = [change(buy.stock_code, a, buy.price, day) for day in sessions[indices[a]:indices[b]]]
        exit_return = change(buy.stock_code, a, buy.price, b, sell.price)
        if None in path or exit_return is None:
            return None
        peak = max(path)
        return round(max(0, peak - exit_return), 2) if peak > 0 else None

    # A buy contributes exactly once, only after its entire lot has been sold.
    sold = defaultdict(int)
    proceeds = defaultdict(lambda: dec(0))
    pending = set()
    rows, profits = [], []
    holding_groups = {'short': [], 'medium': [], 'long': []}
    balance = peak = drawdown = 0
    for row in recent:
        day, code = local_day(row), row.stock_code
        prev = offset(day, -1)
        item = {'id': row.id, 'code': code, 'name': names.get(code, ''), 'day': str(day),
                'direction': row.direction, 'price': row.price, 'quantity': row.quantity,
                'traded_at': utc(row.traded_at).isoformat(), 'pnl': None, 'giveback': None, 'days': None,
                'after': [change(code, day, row.price, offset(day, n)) for n in HORIZONS],
                'entry_move': None, 'short': None, 'value': None, 'signal_day': str(prev) if prev else None}
        if row.direction == 'buy':
            item.update(describe(row, prev))
            if value.get(prev) and value[prev][0] <= utc(row.traded_at):
                item['repair'] = value[prev][2].get(code)
            if offset(day, 5) and offset(day, 5) <= end:
                item.update(excursion([change(code, day, row.price, offset(day, n)) for n in range(6)]))
            item.update(entry_move=change(code, prev, closes.get((code, prev)), day, row.price),
                        short=membership(short, prev, row), value=membership(value, prev, row))
        elif row.id in sales:
            pnl, duration, retreats = -dec(row.fee), 0, []
            for buy, shares in sales[row.id]:
                days = (day - local_day(buy)).days
                duration += days * shares
                cost = shares * (dec(buy.price) + dec(buy.fee) / buy.quantity)
                net = (dec(row.price) - dec(row.fee) / row.quantity) * shares - cost
                sold[buy.id] += shares
                proceeds[buy.id] += net
                if any(state(t, metadata.get(t.id)) == 'pending' for t in (buy, row)):
                    pending.add(buy.id)
                pnl += shares * dec(row.price) - cost
                group = 'short' if days <= 3 else 'medium' if days <= 10 else 'long'
                holding_groups[group].append((cost, net))
                retreat = giveback(buy, row)
                if retreat is not None:
                    retreats.append(retreat)
            pnl = money(pnl)
            profits.append(pnl)
            balance += pnl
            peak = max(peak, balance)
            drawdown = max(drawdown, peak - balance)
            item.update(pnl=pnl, days=round(duration / row.quantity, 1), giveback=max(retreats, default=None))
        rows.append(item)

    buys = [r for r in rows if r['direction'] == 'buy']
    entries = {r.id:r for r in recent if r.direction == 'buy'}
    for item in buys:
        buy = entries[item['id']]
        basis = buy.quantity * dec(buy.price) + dec(buy.fee)
        item['net_return'] = float(100 * proceeds[buy.id] / basis) if (
            sold[buy.id] == buy.quantity and buy.id not in pending and basis > 0) else None
    sells = [r for r in rows if r['direction'] == 'sell']
    gains, losses = [v for v in profits if v > 0], [-v for v in profits if v < 0]
    groups = []
    for key in ('entry_move', 'short', 'value', 'average_down', 'early', 'heavy', 'after_loss', 'weak'):
        for flag in (True, False, None):
            def classify(row):
                v = row[key]
                return v >= 5 if key == 'entry_move' and v is not None else v
            subset = [row for row in buys if classify(row) is flag]
            drops = [r['drawdown'] for r in subset if r['drawdown'] is not None]
            groups.append({'key': key, 'flag': flag, 'max_drawdown': max(drops, default=None),
                           'net': summary([r['net_return'] for r in subset]), **summary([r['after'][2] for r in subset])})
    buckets = []
    for key, lots in holding_groups.items():
        total_cost = sum(cost for cost, _ in lots)
        net = sum(pnl for _, pnl in lots)
        buckets.append({'key': key, 'count': len(lots), 'pnl': money(net),
                        'return_pct': money(100 * net / total_cost) if total_cost else None})
    audits = []
    for review, day in zip(reviews, review_days):
        record = json.loads(review.report_json)
        base = next((d for d in sessions if d >= day), None) if day.year not in missing else None
        target = offset(base, 5) if base else None
        outcome = change(review.code, base, closes.get((review.code, base)), target) if target else None
        audits.append({'id': review.id, 'code': review.code, 'name': names.get(review.code),
                       'reason': review.reason, 'created_at': utc(review.created_at).isoformat(),
                       'model': record['model'], 'result': record['result'], 'labels': record['labels'],
                       'base': base, 'target': target, 'after': round(outcome, 2) if outcome is not None else None})
    return {'audits': audits, 'total': len(trades), 'items': rows[::-1], 'missing_years': sorted(missing),
            'horizons': [{'days': n, 'buy': summary([r['after'][i] for r in buys]),
                          'sell': summary([r['after'][i] for r in sells])} for i, n in enumerate(HORIZONS)],
            'payoff': round(mean(gains) / mean(losses), 2) if gains and losses else None,
            'wins': len(gains), 'losses': len(losses), 'closed': len(profits),
            'max_drawdown': round(drawdown, 2) if profits and len(profits) == len(sells) else None,
            'max_giveback': max((r['giveback'] for r in sells if r['giveback'] is not None), default=None),
            'groups': groups, 'holding_groups': buckets}

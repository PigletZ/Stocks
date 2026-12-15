"""Private stock history, based on the journal and locally archived evidence only."""
import json
from bisect import bisect_left, bisect_right
from decimal import ROUND_HALF_UP

from sqlmodel import select

from ..models import (HoldingReconciliationSnapshot as Snapshot, HoldingSnapshotContext as Context,
                      HoldingSnapshotTime as Clock, ShortTermEvent as Event, StockDailyQuote, TradeJournal)
from . import trade_fees as fees
from .account_returns import closed_through, trading_days
from .holding_reconciliation import row_value, snapshot_order
from .holding_scope import SH, utc
from .price_basis import load_stock_factors, positive_decimal
from .runtime_state import utc_now
from .trade_analysis import analyze, local_day
from .trade_fees import dec, money


def risk_events(session, code, now):
    events = session.exec(select(Event).where(Event.subject == code, Event.kind.startswith('risk_', autoescape=True),
        Event.detected_at <= now.replace(tzinfo=None), Event.business_date <= now.astimezone(SH).date())
        .order_by(Event.detected_at, Event.id))
    last, rows = {}, []
    for event in events:
        previous = last.get(event.event_key)
        last[event.event_key] = event
        data = json.loads(event.snapshot_json)
        if previous and (previous.active, previous.level) == (event.active, event.level):
            continue
        if not event.active:
            action = '撤回' if not event.notify and '撤回' in data.get('rule', '') else '解除'
        elif previous and previous.active:
            action = '升级' if event.level > previous.level else '降级'
        else:
            action = '再次触发' if previous else '触发'
        rows.append(dict(id=event.id, day=event.business_date, mode=event.mode, action=action, active=event.active,
                         detected_at=utc(event.detected_at).isoformat(), level=event.level,
                         title=data.get('risk') or event.title, rule=data.get('rule'), actual=data.get('actual'),
                         unit=data.get('unit'), observed_at=data.get('observed_at')))
    return rows


def snapshots(session, code, today):
    results = []
    for snap, context, clock in session.exec(select(Snapshot, Context, Clock.clock)
            .outerjoin(Context, Context.snapshot_id == Snapshot.id).outerjoin(Clock, Clock.snapshot_id == Snapshot.id)
            .where(Snapshot.snapshot_date <= today, Snapshot.rows_json.contains(code)).order_by(*snapshot_order())):
        entries = json.loads(snap.rows_json)
        row = next((r for r in entries if r['code'] == code), None)
        if not row:
            continue
        total = positive_decimal(context.total_assets) if context and context.complete else None
        valid = all(not r['quantity'] or row_value(r) for r in entries)
        weight = money(row_value(row) * 100 / total) if total and valid else None
        results.append(dict(id=snap.id, day=snap.snapshot_date, clock=clock, quantity=row['quantity'], weight=weight))
    return results


def episodes(session, code, rows, now, calendar):
    trades = session.exec(select(TradeJournal).where(TradeJournal.stock_code == code,
        TradeJournal.traded_at <= now.replace(tzinfo=None)).order_by(TradeJournal.traded_at, TradeJournal.id)).all()
    if not trades:
        return [], False
    meta = fees.records(session)
    _, matched, invalid = fees.match_fifo(trades, meta)
    by_id = {r['id']: r for r in rows}
    for t in trades:
        by_id[t.id].update(note=t.note, fee=t.fee, fee_mode=fees.state(t, meta.get(t.id)))
    if invalid:
        return [], True
    first, end = local_day(trades[0]), closed_through(now)
    days, missing = trading_days(first, end, calendar)
    quotes = dict(session.exec(select(StockDailyQuote.trade_date, StockDailyQuote.close).where(
        StockDailyQuote.stock_code == code, StockDailyQuote.trade_date.between(first, end))).all())
    factors = load_stock_factors(session, [code], first, end)
    periods, qty = [], 0
    for i, t in enumerate(trades):
        day = local_day(t)
        if not qty:
            period = dict(start=day, end=None, realized=None, samples=0, expected=0,
                          high=None, low=None, high_day=None, low_day=None, factor_change=False,
                          estimated=False, pending=False, legacy=False, incomplete=False)
            periods.append(period)
            basis = realized = dec(0)
            starting_factor = positive_decimal(factors.get((code, day)))
        row = by_id[t.id]
        if row['fee_mode'] in ('estimated', 'pending', 'legacy'):
            period[row['fee_mode']] = True
        if t.direction == 'buy':
            qty += t.quantity
            basis += fees.lot_cost(t, 0, t.quantity)
        else:
            qty -= t.quantity
            for _, _, cost, net in matched[t.id][0]:
                basis -= cost
                realized += net
        row.update(remaining=qty, cost=float((basis / qty).quantize(dec('0.001'), rounding=ROUND_HALF_UP))
                   if qty and not period['pending'] else None, estimated=period['estimated'])
        period['realized'] = None if period['pending'] else money(realized)
        if not qty:
            period['end'] = day
            continue
        next_day = local_day(trades[i+1]) if i+1 < len(trades) else None
        stop = bisect_left(days, next_day) if next_day else bisect_right(days, end)
        if any(day.year <= y <= (next_day or end).year for y in missing) or (day <= end and day not in days):
            period['incomplete'] = True
        # Use only the final inventory of each day. A sale before close removes its shares.
        for d in days[bisect_left(days, day):stop]:
            period['expected'] += 1
            factor = positive_decimal(factors.get((code, d)))
            if factor and starting_factor and factor != starting_factor:
                period['factor_change'] = True
            price = positive_decimal(quotes.get(d))
            if not price or period['pending'] or period['factor_change']:
                continue
            if not starting_factor or not factor:
                period['incomplete'] = True
            pnl = money(price * qty - basis)
            period['samples'] += 1
            if period['high'] is None or pnl > period['high']:
                period.update(high=pnl, high_day=d)
            if period['low'] is None or pnl < period['low']:
                period.update(low=pnl, low_day=d)
    return periods[::-1], False


def dossier(session, code, now=None, calendar=None):
    now = utc(now or utc_now())
    report = analyze(session, now, calendar, symbol=code)
    periods, invalid = episodes(session, code, report['items'], now, calendar)
    return dict(code=code, trades=report['items'], audits=report['audits'], periods=periods, invalid=invalid,
                risks=risk_events(session, code, now), snapshots=snapshots(session, code, now.astimezone(SH).date()))

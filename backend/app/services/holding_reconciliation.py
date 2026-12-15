"""Compare confirmed single-account holdings with dated trades and published strategy lists."""
import hashlib
import json
from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import case, func
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import select

from ..models import (HoldingReconciliationSnapshot as Snapshot, HoldingSnapshotContext as Context,
                      HoldingSnapshotTime as Clock, Stock, StrategyShortSnapshot, TradeJournal)
from .journal_service import JournalService
from .holding_scope import cutoff_for
from . import trade_fees as fees
from .holding_scope import SH, positions, utc
from .runtime_state import utc_now
from .strategy_value_versions import snapshot_record

CENT = Decimal('0.01')


def money(value):
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def row_value(row):
    if row['quantity'] == 0:
        return Decimal(0)
    if row.get('market_value') is not None:
        return money(row['market_value'])
    if row.get('quote_price') is not None:
        return money(Decimal(str(row['quote_price'])) * row['quantity'])
    return None


def validate_amounts(rows, complete, account):
    if not rows and not (complete and account.get('market_value') == 0):
        raise ValueError('请选择持仓行。确认空仓时请填写总市值 0 并勾选全部持仓')
    if any(money(value) != Decimal(str(value)) for value in account.values()):
        raise ValueError('账户金额最多保留两位小数')
    for row in rows:
        if row.get('broker_pnl') is not None and money(row['broker_pnl']) != Decimal(str(row['broker_pnl'])):
            raise ValueError('持仓盈亏最多保留两位小数')
        amount, quote, shares = row['market_value'], row['quote_price'], row['quantity']
        if row['quantity_source'] == 'estimated' and (not amount or not quote or not shares):
            raise ValueError(f"{row['code']} 推算股数需要正市值和现价")
        if amount is not None:
            if money(amount) != Decimal(str(amount)) or (shares == 0) != (amount == 0):
                raise ValueError(f"{row['code']} 请核对市值精度及持仓股数")
            if quote and money(Decimal(str(quote)) * shares) != money(amount):
                raise ValueError(f"{row['code']} 股数乘现价与市值不一致，请核对原图或清空不确定的金额")
    values = [row_value(row) for row in rows]
    known = sum(v for v in values if v is not None)
    market, total = account.get('market_value'), account.get('total_assets')
    if market is not None:
        if (known > money(market) or (market == 0 and any(r['quantity'] for r in rows))
                or (complete and (None in values or known != money(market)))):
            raise ValueError('已选持仓与总市值不符。请核对金额、补全持仓或取消全部持仓勾选')
    if total is not None and max(known, money(market or 0), money(account.get('available_cash', 0))) > money(total):
        raise ValueError('持仓市值或可用资金超过总资产，请核对普通证券账户金额')


def observed(day, clock):
    return datetime.combine(day, time.fromisoformat(clock), tzinfo=SH)


def snapshot_end(day, clock):
    """Exclusive UTC boundary for the last unit visible in a screenshot."""
    if not clock:
        return utc(datetime.combine(day + timedelta(days=1), time.min, tzinfo=SH)).replace(tzinfo=None)
    step = timedelta(minutes=1) if len(clock) == 5 else timedelta(seconds=1)
    return utc(observed(day, clock) + step).replace(tzinfo=None)


def snapshot_cutoff(day, clock):
    return min(cutoff_for(day), snapshot_end(day, clock))


def snapshot_order():
    through = case((func.length(Clock.clock) == 5, Clock.clock + ':59'), else_=Clock.clock)
    return Snapshot.snapshot_date.desc(), through.desc(), Snapshot.id.desc()


def snapshot_summaries(session):
    records = session.exec(select(Snapshot.id, Snapshot.snapshot_date, Snapshot.created_at,
        func.json_array_length(Snapshot.rows_json), Context, Clock.clock).outerjoin(Context, Context.snapshot_id == Snapshot.id)
        .outerjoin(Clock, Clock.snapshot_id == Snapshot.id).order_by(*snapshot_order()))
    return [{'id': identifier, 'date': str(day), 'saved_at': utc(created_at).isoformat(), 'count': count,
             'captured_time': clock, 'account': account_fields(context), 'complete': bool(context and context.complete)}
            for identifier, day, created_at, count, context, clock in records]


def account_fields(context):
    return context.model_dump(exclude={'snapshot_id', 'complete'}, exclude_none=True) if context else {}


def strategy_lists(session, day, codes):
    """Read each dated archive once. Missing archive and absent symbol have distinct meanings."""
    short = session.get(StrategyShortSnapshot, day)
    value = snapshot_record(session, day)
    short_data = json.loads(short.payload_json) if short else {}
    value_data = json.loads(value.payload_json) if value else {}
    repair_data = value_data.get('repair') or {}

    def index(data):
        return {row['code']: row for row in data.get('items', []) if row['code'] in codes}

    short_rows, value_rows, repairs = index(short_data), index(value_data), index(repair_data)
    result = {}
    for code in codes:
        s, v = short_rows.get(code, {}), value_rows.get(code, {})
        result[code] = {
            'short': None if 'items' not in short_data else {
                'listed': code in short_rows, 'rank': s.get('rank'), 'multiple': s.get('amount_multiple'),
                'breakout': s.get('breakout_level')},
            'value': None if 'items' not in value_data else {
                'listed': code in value_rows, 'rank': v.get('value_rank'), 'discount': v.get('discount'),
                'repair': repairs.get(code, {}).get('status') if repair_data.get('ready') else None},
        }
    return result, value.version if value else None


def reconcile(entry, qty, position, traded):
    """Value both sides at the screenshot price. A fee gap is only a hypothesis."""
    result = {'issues': []}
    if not entry or qty is None:
        return result
    quote, shares = entry.get('quote_price'), entry['quantity']
    if quote and entry.get('market_value') is not None:
        result['market_gap'] = fees.money(fees.dec(entry['market_value']) - fees.dec(quote) * qty)
    if shares != qty or not position:
        return result
    result['ledger_cost'] = position['cost_price']
    if entry.get('cost_price') is not None:
        gap = fees.dec(entry['cost_price']) - fees.dec(position['cost_price'])
        result['cost_gap'] = float(gap)
        if gap:
            result['issues'].append('成本口径或费用')
    if quote:
        result['ledger_pnl'] = fees.valuation(position, quote)['unrealized_pnl']
        if entry.get('broker_pnl') is not None:
            gap = money(entry['broker_pnl']) - money(result['ledger_pnl'])
            result['pnl_gap'] = float(gap)
            if gap:
                result['issues'].append('盈亏差异')
            if all(t.direction == 'buy' for t in traded):
                result['possible_fee_gap'] = float(-gap)
    return result


def scenarios(market, assets):
    if not market or not assets:
        return []
    return [{'shock': shock, 'pnl': fees.money(fees.dec(market) * shock / 100),
             'impact': fees.money(fees.dec(market) * shock / fees.dec(assets))}
            for shock in (-10, -5, -3, 5, 10)]


def snapshot_view(session, snapshot):
    day = snapshot.snapshot_date
    context = session.get(Context, snapshot.id)
    complete = bool(context and context.complete)
    account = account_fields(context)
    saved = {row['code']: row for row in json.loads(snapshot.rows_json)}
    clock = session.get(Clock, snapshot.id)
    previous = session.exec(select(Snapshot).outerjoin(Clock, Clock.snapshot_id == Snapshot.id)
                            .where(Snapshot.snapshot_date < day).order_by(*snapshot_order()).limit(1)).first()
    prior = {row['code']: row for row in json.loads(previous.rows_json)} if previous else {}
    prior_context = session.get(Context, previous.id) if previous else None
    prior_complete = bool(prior_context and prior_context.complete)
    cutoff = snapshot_cutoff(day, clock.clock if clock else None)
    ledger = positions(session, day, now=cutoff, include_manual=False)
    basis = JournalService().get_position_map(session, cutoff)
    trades = {}
    running = {}
    for trade in session.exec(select(TradeJournal).where(TradeJournal.traded_at < cutoff)
                              .order_by(TradeJournal.traded_at, TradeJournal.id)):
        code = trade.stock_code
        if not running.get(code):
            trades[code] = []
        trades[code].append(trade)
        running[code] = running.get(code, 0) + (trade.quantity if trade.direction == 'buy' else -trade.quantity)
    records = fees.records(session)
    invalid = set(ledger['invalid_codes'])
    codes = set(saved) | {code for code, row in prior.items() if row['quantity']}
    if complete:
        codes.update(ledger['positions'])
        codes.update(invalid)
    extra = codes - saved.keys() - prior.keys()
    names = dict(session.exec(select(Stock.code, Stock.name).where(Stock.code.in_(extra))).all()) if extra else {}
    held = {code for code, row in saved.items() if row['quantity']}
    signals, version = strategy_lists(session, day, held) if held else ({}, None)
    earlier = strategy_lists(session, previous.snapshot_date, held)[0] if previous and held else {}
    rows = []
    for code in sorted(codes):
        entry = saved.get(code)
        broker = entry['quantity'] if entry else (0 if complete else None)
        before = prior[code]['quantity'] if code in prior else (0 if prior_complete else None)
        quantity = ledger['positions'].get(code, {}).get('quantity', 0) if code not in invalid else None
        market = row_value(entry) if entry else None
        details = entry or {'code': code, 'name': prior.get(code, {}).get('name') or names.get(code, code),
                            'quantity': broker, 'quantity_source': None, 'market_value': None,
                            'cost_price': None, 'quote_price': None}
        history = trades.get(code, [])
        check = reconcile(entry, quantity, basis.get(code), history)
        if entry and any(fees.state(t, records.get(t.id)) == 'pending' for t in history):
            check['issues'].append('有待补费用')
        if entry and any(fees.state(t, records.get(t.id)) == 'estimated' for t in history):
            check['issues'].append('含预估费用')
        rows.append({**details, **check, 'scenarios': scenarios(market, account.get('total_assets')),
                     'ledger_quantity': quantity, 'previous_quantity': before,
                     'difference': broker - quantity if broker is not None and quantity is not None else None,
                     'change': broker - before if broker is not None and before is not None else None,
                     'weight_pct': float(market) * 100 / account['total_assets']
                     if market is not None and account.get('total_assets') else None,
                     'signals': signals.get(code), 'previous_signals': earlier.get(code)})
    return {'id': snapshot.id, 'date': str(day), 'saved_at': utc(snapshot.created_at).isoformat(),
            'captured_time': clock.clock if clock else None,
            'account': account, 'complete': complete, 'count': len(saved), 'value_version': version,
            'previous_date': str(previous.snapshot_date) if previous else None, 'items': rows}


def save_snapshot(session, day, items, complete=False, account=None, captured_time=None):
    if day > utc_now().astimezone(SH).date():
        raise ValueError('截图日期不能晚于今天')
    if captured_time and observed(day, captured_time) > utc_now():
        raise ValueError('截图时间不能晚于当前北京时间')
    codes = {item.code for item in items}
    if len(codes) != len(items):
        raise ValueError('同一股票只保存一行，请核对截图范围或合计数量')
    names = dict(session.exec(select(Stock.code, Stock.name).where(Stock.code.in_(codes))).all())
    if unknown := codes - names.keys():
        raise ValueError('请核对未匹配的股票代码 ' + '、'.join(sorted(unknown)))
    payload = [item.model_dump(mode='json') for item in sorted(items, key=lambda row: row.code)]
    for row in payload:
        if row.get('broker_pnl') is None:
            row.pop('broker_pnl', None)
    amounts = account.model_dump(exclude_none=True) if account else {}
    validate_amounts(payload, complete, amounts)
    # Preserve the original fingerprint for old clients and partial snapshots without account data.
    key = [str(day), payload]
    if captured_time:
        key.append(captured_time)
    if amounts or complete:
        key.append({'complete': complete, 'account': amounts})
    fingerprint = hashlib.sha256(json.dumps(key, sort_keys=True, allow_nan=False).encode()).hexdigest()
    rows = [{**row, 'name': names[row['code']]} for row in payload]
    statement = insert(Snapshot).values(snapshot_date=day, fingerprint=fingerprint,
        rows_json=json.dumps(rows, ensure_ascii=False, allow_nan=False))
    session.exec(statement.on_conflict_do_nothing(index_elements=['fingerprint']))
    snapshot = session.exec(select(Snapshot).where(Snapshot.fingerprint == fingerprint)).one()
    if captured_time:
        session.exec(insert(Clock).values(snapshot_id=snapshot.id, clock=captured_time)
                     .on_conflict_do_nothing(index_elements=['snapshot_id']))
    if amounts or complete:
        session.exec(insert(Context).values(snapshot_id=snapshot.id, complete=complete, **amounts)
                     .on_conflict_do_nothing(index_elements=['snapshot_id']))
    from .holding_risk import refresh_weight
    refresh_weight(session, day, utc_now())
    session.commit()
    return snapshot_view(session, snapshot)

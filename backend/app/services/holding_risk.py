"""Holding risk rules on dated evidence. No market requests and no simulated fills."""
import json
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from statistics import median

from sqlmodel import select

from ..models import (Bar, HoldingReconciliationSnapshot, HoldingSnapshotContext, HoldingSnapshotTime, IndexDaily,
                      ShortTermMinute, ShortTermPeriod, Stock, StockDailyQuote, TradeJournal)
from .holding_reconciliation import observed, row_value, scenarios, snapshot_order, snapshot_end
from .runtime_state import utc_now
from .trade_fees import dec, money
from .holding_scope import SH, utc
from .price_basis import positive_decimal
from .review_records import chunks
from .short_term import candidate, iso

BENCHMARKS = {'SH': ('000001', '上证指数'), 'SZ': ('399001', '深证成指')}


def time_utc(day, clock):
    return datetime.combine(day, clock, tzinfo=SH).astimezone(timezone.utc).replace(tzinfo=None)


def raw_day_bars(session, codes, days):
    """Only exact, unadjusted daily bars. A missing low must not be inferred from the close."""
    result = {}
    for batch in chunks(list(codes)):
        rows = session.exec(select(Bar).where(Bar.stock_code.in_(batch), Bar.interval == '1d',
            Bar.adjusted.is_(False), Bar.timestamp.in_([datetime.combine(d, time.min) for d in days])))
        for row in rows:
            prices = [positive_decimal(x) for x in (row.open, row.high, row.low, row.close)]
            if all(prices) and row.low <= min(row.open, row.close) <= max(row.open, row.close) <= row.high:
                result[row.stock_code, row.timestamp.date()] = prices
    return result


def risk(code, name, day, mode, kind, title, value, threshold, hit, severe, detail, stamp, unit='%'):
    item = candidate(day, mode, 'risk_' + kind, code, f'{name} · {title}', 2 if hit and severe else 1,
                     str(value), str(threshold), detail, stamp, triggered=bool(hit), name=name, unit=unit)
    item['snapshot']['risk'] = title
    return item


def price_risks(code, name, day, mode, stamp, previous, low, opening, peak, last):
    """All supplied prices must be on one basis. Intraday observations are provisional."""
    if not previous or not last:
        return []
    output = []
    live = mode == 'intraday'
    basis = '盘中原价暂判，除权日需复核。' if live else '前日价格按当日因子折算。'
    change = (last / previous - 1) * 100
    if low:
        distance = (last / low - 1) * 100
        output.append(risk(code, name, day, mode, 'support', '跌破前日低点', distance, 0,
                           last < low, distance <= -3,
                           f'{basis}价格 {last:.2f} 元，前一交易日低点 {low:.2f} 元，低于该价触发。', stamp))
    if opening:
        gap = (opening / previous - 1) * 100
        output.append(risk(code, name, day, mode, 'gap', '高开低走', change, -2,
                           gap >= 1 and change <= -2, change <= -5,
                           f'{basis}开盘涨跌 {gap:.2f}%，现较前收 {change:.2f}%。高开至少 1% 且跌幅达到 2%。', stamp))
    if peak:
        advance = (peak / previous - 1) * 100
        reversal = (last / peak - 1) * 100
        label = '已采样价格最高值' if live else '日内最高价'
        output.append(risk(code, name, day, mode, 'reversal', '冲高回落', reversal, -4,
                           advance >= 2 and reversal <= -4, reversal <= -7,
                           f'{basis}{label} {peak:.2f} 元，较前收 {advance:.2f}%。上涨至少 2% 后回落 4% 以上触发。', stamp))
    return output


def plan_floor(session, code, name, day, mode, stamp, raw):
    """Only explicit price thresholds set before this observation. Never infer free-text intent."""
    if not raw:
        return []
    from ..models import DecisionPlan
    record = session.exec(select(DecisionPlan).where(DecisionPlan.code == code,
        DecisionPlan.created_at < stamp).order_by(DecisionPlan.id.desc()).limit(1)).first()
    if not record or record.retired:
        return []
    plan = json.loads(record.content)
    floor = positive_decimal(plan.get('floor'))
    if not floor or plan['until'] < str(day):
        return []
    rule = f'计划 #{record.id} · 未复权价格 ≤ {floor} 元，除权时请复核。'
    item = risk(code, name, day, mode, 'plan_floor', '触及计划失效价', raw, floor,
                raw <= floor, raw <= floor, rule, iso(stamp), '元')
    item['snapshot']['plan_version'] = record.id
    return [item]


def close_risks(session, scope, days, quotes, factors):
    held = scope['holdings']
    if not held or len(days) < 2:
        return []
    day, prior = days[-1], days[-2]
    stamp = iso(time_utc(day, time(15)))
    bars = raw_day_bars(session, held, [prior, day])
    exchanges = {}
    for batch in chunks(list(held)):
        exchanges.update(session.exec(select(Stock.code, Stock.exchange).where(Stock.code.in_(batch))).all())
    indices = {row.code: row for row in session.exec(select(IndexDaily).where(IndexDaily.trade_date == day))}
    output = []
    for code in held:
        name = scope['names'].get(code, code)
        rows = [quotes.get((code, d)) for d in days]
        prices = [positive_decimal(r.close) if r else None for r in rows]
        output.extend(plan_floor(session, code, name, day, 'close', time_utc(day, time(15)), prices[-1]))
        weights = [positive_decimal(factors.get((code, d))) for d in days]
        if not all(prices[-2:] + weights[-2:]) or not positive_decimal(rows[-1].amount):
            continue
        adjusted = [p * f / weights[-1] if p and f else None for p, f in zip(prices, weights)]
        previous, last = adjusted[-2:]
        change = (last / previous - 1) * 100
        old, new = bars.get((code, prior)), bars.get((code, day))
        low = old[2] * weights[-2] / weights[-1] if old and old[3] == prices[-2] else None
        opening, peak = new[:2] if new and new[3] == last else (None, None)
        output.extend(price_risks(code, name, day, 'close', stamp, previous, low, opening, peak, last))
        index_code, label = BENCHMARKS.get(exchanges.get(code), (None, None))
        index = indices.get(index_code)
        if index and positive_decimal(index.close) and index.change_pct is not None:
            pct = Decimal(str(index.change_pct))
            if pct.is_finite():
                excess = change - pct
                output.append(risk(code, name, day, 'close', 'lag', '显著弱于指数', excess, -4,
                    excess <= -4, excess <= -7,
                    f'个股复权涨跌 {change:.2f}%，{label} {pct:.2f}%，落后至少 4 个百分点。', stamp, '个百分点'))
        amounts = [positive_decimal(r.amount) if r else None for r in rows[-11:-1]]
        if len(adjusted) == 21 and all(adjusted) and all(amounts):
            distance = (last * 20 / sum(adjusted[:-1]) - 1) * 100
            multiple = positive_decimal(rows[-1].amount) / median(amounts)
            output.append(risk(code, name, day, 'close', 'stall', '高位放量滞涨', multiple, '1.5',
                distance >= 12 and multiple >= Decimal('1.5') and change <= 1, change <= -3,
                f'高于前 20 日复权均价 {distance:.2f}%（至少 12%），成交额达到前 10 日中位数 1.5 倍，'
                f'日涨幅 {change:.2f}%（不超过 1%）。', stamp, '倍'))
        turnover = [positive_decimal(r.turnover_rate) if r else None for r in rows[-3:]]
        if len(rows) >= 4 and all(adjusted[-4:]) and all(turnover):
            declines = sum(a > b for a, b in zip(adjusted[-4:-1], adjusted[-3:]))
            net = (last / adjusted[-4] - 1) * 100
            output.append(risk(code, name, day, 'close', 'churn', '连续高换手走弱', net, 0,
                min(turnover) >= 20 and declines >= 2 and net < 0, net <= -7,
                f'连续 3 日换手率均达到 20%（最低 {min(turnover):.2f}%），至少两天下跌且复权累计为负。', stamp))
    return output


def samples(session, codes, day, now, period):
    table = ShortTermPeriod if period == 30 else ShortTermMinute
    start = time_utc(day, time.min)
    cutoff = min(utc(now).replace(tzinfo=None), time_utc(day, time(15)))
    grouped = {}
    if codes:
        rows = session.exec(select(table).where(table.stock_code.in_(codes), table.bar_time >= start,
            table.bar_time <= cutoff).order_by(table.bar_time))
        for row in rows:
            if positive_decimal(row.close) and positive_decimal(row.amount):
                grouped.setdefault(row.stock_code, []).append(row)
    return grouped


def intraday_risks(session, scope, day, calendar, series):
    if not calendar or day not in calendar[0] or not series:
        return []
    earlier = [d for d in calendar[0] if d < day]
    if not earlier:
        return []
    prior = earlier[-1]
    bars = raw_day_bars(session, series, [prior])
    quotes = dict(session.exec(select(StockDailyQuote.stock_code, StockDailyQuote.close).where(
        StockDailyQuote.stock_code.in_(series), StockDailyQuote.trade_date == prior)).all())
    output = []
    for code, rows in series.items():
        previous = positive_decimal(quotes.get(code))
        old = bars.get((code, prior))
        low = old[2] if old and old[3] == previous else None
        opening = positive_decimal(rows[0].opening) if isinstance(rows[0], ShortTermPeriod) and (
            rows[0].bar_time == time_utc(day, time(10))) else None
        values = [positive_decimal(r.close) for r in rows]
        values.extend(positive_decimal(r.opening) for r in rows if isinstance(r, ShortTermPeriod))
        peak = max(v for v in values if v)
        output.extend(plan_floor(session, code, scope['names'].get(code, code), day, 'intraday',
                                 rows[-1].bar_time, positive_decimal(rows[-1].close)))
        output.extend(price_risks(code, scope['names'].get(code, code), day, 'intraday',
            iso(rows[-1].bar_time), previous, low, opening, peak, positive_decimal(rows[-1].close)))
    return output

def snapshot_query():
    snap, context, clock = HoldingReconciliationSnapshot, HoldingSnapshotContext, HoldingSnapshotTime
    return (select(snap).outerjoin(clock, clock.snapshot_id == snap.id)
            .outerjoin(context, context.snapshot_id == snap.id).order_by(*snapshot_order()))


def complete_snapshot(session, day):
    return session.exec(snapshot_query().where(HoldingReconciliationSnapshot.snapshot_date <= day,
        HoldingSnapshotContext.complete.is_(True), HoldingSnapshotContext.total_assets > 0).limit(1)).first()


def valuation_gaps(snapshot):
    return [r['code'] for r in json.loads(snapshot.rows_json)
            if r['quantity'] and not row_value(r)]


def trades_after(session, base, now):
    clock = session.get(HoldingSnapshotTime, base.id)
    start = snapshot_end(base.snapshot_date, clock.clock if clock else None)
    # A date-only snapshot cannot describe a subsequent trade made after it was saved.
    if not clock:
        start = min(start, utc(base.created_at).replace(tzinfo=None))
    return session.exec(select(TradeJournal.id).where(TradeJournal.traded_at >= start,
        TradeJournal.traded_at <= utc(now).replace(tzinfo=None)).limit(1)).first() is not None


def account_snapshot(session, day, now=None):
    latest = complete_snapshot(session, day)
    if not latest or latest.snapshot_date != day:
        latest = session.exec(snapshot_query().where(HoldingReconciliationSnapshot.snapshot_date == day).limit(1)).first()
    until = min(utc(now or utc_now()), utc(snapshot_end(day, None)) - timedelta(microseconds=1))
    if not latest or trades_after(session, latest, until):
        return None, {}
    context = session.get(HoldingSnapshotContext, latest.id)
    total = positive_decimal(context.total_assets) if context and context.complete else None
    weights = {}
    if total and not valuation_gaps(latest):
        for row in json.loads(latest.rows_json):
            amount = row_value(row)
            if amount is not None:
                weights[row['code']] = (row['quantity'], amount * 100 / total)
    return latest, weights


def projected_weights(session, base, booked, series, now, due, prior):
    """Reprice the entire matched account together. Never supplies a rule or notification."""
    held = booked['positions']
    day = now.astimezone(SH).date()
    if not base or base.snapshot_date not in (prior, day) or not prior:
        return {}, '需要今天或上一交易日的完整账户快照'
    clock = session.get(HoldingSnapshotTime, base.id)
    if not clock and base.snapshot_date == day:
        return {}, '今日快照缺少截图时间，仅显示截图仓位'
    start = snapshot_end(base.snapshot_date, clock.clock if clock else None)
    if booked['invalid_codes'] or any(h['source'] != 'journal' for h in held.values()):
        return {}, '存在手工持仓或台账异常'
    if trades_after(session, base, now):
        return {}, '快照后有成交，请重新核对账户'
    rows = {r['code']: r for r in json.loads(base.rows_json) if r['quantity']}
    if not rows or {k: v['quantity'] for k,v in rows.items()} != {k: v['quantity'] for k,v in held.items()}:
        return {}, '完整快照与台账股数不一致'
    # A later partial snapshot cannot silently change the cash or inventory assumption.
    snap = HoldingReconciliationSnapshot
    for other in session.exec(select(snap).where(snap.snapshot_date.between(base.snapshot_date, day), snap.id != base.id)):
        other_clock = session.get(HoldingSnapshotTime, other.id)
        if other.snapshot_date == base.snapshot_date:
            if clock and other_clock:
                if (snapshot_end(other.snapshot_date, other_clock.clock), other.id) < (start, base.id):
                    continue
            elif other.id < base.id:
                continue
        return {}, '另有待核对快照，请重新确认完整账户'
    if not all(series.get(code) for code in rows):
        return {}, '等待全部持仓取得同一时点的行情'
    stamps = {series[code][-1].bar_time for code in rows}
    if len(stamps) != 1 or min(stamps) < start or (due and min(stamps) < due[-1]):
        return {}, '等待快照后同一时点的最新采样'
    account = session.get(HoldingSnapshotContext, base.id)
    values = [row_value(r) for r in rows.values()]
    if None in values or sum(values) > dec(account.total_assets):
        return {}, '快照市值或总资产不完整'
    cash = dec(account.total_assets) - sum(values)
    prices = {code: dec(series[code][-1].close) * r['quantity'] for code, r in rows.items()}
    total = cash + sum(prices.values())
    return {code: {'weight': money(amount * 100 / total), 'scenarios': scenarios(amount, total),
                   'sample_time': iso(min(stamps))} for code, amount in prices.items()}, None


def concentration(session, scope, day, *, account=None):
    if not scope['holdings']:
        return []
    stamp = scope.get('captured_at')
    latest, weights = account or account_snapshot(session, day, datetime.fromisoformat(stamp) if stamp else None)
    if not latest or not weights:
        return []
    output = []
    clock = session.get(HoldingSnapshotTime, latest.id)
    stamp = utc(observed(day, clock.clock)).isoformat() if clock else iso(latest.created_at)
    for code, position in scope['holdings'].items():
        quantity, weight = weights.get(code, (None, None))
        if quantity != position['quantity'] or weight is None:
            continue
        item = risk(code, scope['names'].get(code, code), day, 'close', 'weight', '单票仓位集中',
                    weight, 40, weight >= 40, weight >= 70,
                    f'完整持仓快照中该股占账户总资产 {weight:.2f}%，达到 40% 提醒，达到 70% 升级。'
                    '按截图账户数据核对，非实时仓位。', stamp)
        item['snapshot'].update(source='已核对的持仓快照', snapshot_id=latest.id)
        output.append(item)
    return output


def expire_weights(session):
    """Keep the original evidence but withdraw today's obsolete alert after a ledger edit."""
    from .short_term import current_events, persist
    from .holding_scope import positions
    now = utc_now()
    day = now.astimezone(SH).date()
    active = [r for r in current_events(session, day, 'close') if r.kind == 'risk_weight' and r.active]
    if not active:
        return
    _, weights = account_snapshot(session, day, now)
    held = positions(session, day, now)['positions']
    updates = []
    for row in active:
        if row.subject in weights and weights[row.subject][0] == held.get(row.subject, {}).get('quantity'):
            continue
        evidence = json.loads(row.snapshot_json)
        evidence.update(rule='台账已变化，旧仓位提醒已撤回。请重新核对完整快照。', observed_at=now.isoformat())
        updates.append(dict(key=row.event_key, day=day, mode=row.mode, category=row.category,
            subject=row.subject, kind=row.kind, title=row.title, level=row.level, active=False, snapshot=evidence))
    if updates:
        persist(session, updates, now, notify=False, commit=False)


def refresh_weight(session, day, now):
    """Also check on snapshot import, even if the next quote scan is hours away."""
    from .short_term import preferences, monitoring_scope, attach_holding_scope, persist
    config = preferences()
    if not config.enabled or not config.include_holdings or day != utc(now).astimezone(SH).date():
        return 0
    scope = monitoring_scope(session, day, config, now)
    items = concentration(session, scope, day)
    attach_holding_scope(items, scope)
    return persist(session, items, now, commit=False) if items else 0

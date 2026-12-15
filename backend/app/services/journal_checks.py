"""Read-only ledger checks using local data. Missing evidence never creates transactions."""
import json
from datetime import time, timedelta

from sqlmodel import select

from ..models import (HoldingReconciliationSnapshot as Snapshot, HoldingSnapshotContext,
                      HoldingSnapshotTime, StockDailyQuote, TradeJournal)
from . import holding_risk, trade_drafts, trade_fees
from .etf_service import EtfService
from .holding_reconciliation import snapshot_cutoff
from .holding_scope import SH, positions, utc
from .journal_service import JournalService
from .price_basis import load_stock_factors, positive_decimal
from .review_records import chunks
from .runtime_state import utc_now


def check(session, now=None, calendar=None):
    now = utc(now or utc_now())
    local = now.astimezone(SH)
    day = local.date()
    trades = session.exec(select(TradeJournal).order_by(TradeJournal.traded_at.desc(), TradeJournal.id.desc())).all()
    booked = positions(session, day, now, include_manual=False)
    held = booked['positions']
    issues = {key: [] for key in ('fills', 'fees', 'snapshot', 'quotes')}
    records = trade_fees.records(session)
    for trade in trades:
        stamp = utc(trade.traded_at)
        label = stamp.astimezone(SH).strftime('%Y-%m-%d %H:%M:%S') + (' 买入' if trade.direction == 'buy' else ' 卖出')
        info = dict(code=trade.stock_code, trade_id=trade.id, action='edit')
        if stamp > now:
            issues['fills'].append(dict(**info, text=label + ' · 时间晚于现在'))
            continue
        state = trade_fees.state(trade, records.get(trade.id))
        if state in ('pending', 'estimated'):
            note = '费用待补' if state == 'pending' else f'预估费用 {trade.fee:.2f} 元，待核实'
            issues['fees'].append(dict(**info, text=label + ' · ' + note))
    for group, _, _ in trade_drafts.groups(session):
        issues['fills'].append(dict(code=group['code'], action='drafts',
            text=f"{len(group['items'])} 笔暂存 · " + (group['problem'] or '已匹配，待确认')))
    for code in booked['invalid_codes']:
        issues['fills'].append(dict(code=code, action='ledger', text='历史持仓异常，请按成交时间核对买卖顺序和股数'))

    dates = (calendar or EtfService().cached_trade_dates)(day - timedelta(days=35), day)
    market_days = sorted(d for d in dates[0] if d <= day) if dates else []
    closed = [d for d in market_days if d < day or local.time() >= time(15)]
    expected = closed[-1] if closed else None
    base = holding_risk.complete_snapshot(session, day)
    latest = session.exec(holding_risk.snapshot_query().where(Snapshot.snapshot_date <= day).limit(1)).first()
    if held or latest:
        if not base:
            issues['snapshot'].append(dict(action='snapshot', text='缺少含总资产的完整持仓快照'))
        elif not market_days and base.snapshot_date < day:
            issues['snapshot'].append(dict(action='snapshot',
                text=f'最近完整快照为 {base.snapshot_date}，缺少交易日历，时效待核对'))
        elif market_days and base.snapshot_date < market_days[-1]:
            issues['snapshot'].append(dict(action='snapshot',
                text=f'最近完整快照为 {base.snapshot_date}，待补 {market_days[-1]} 的账户数据'))
        elif holding_risk.trades_after(session, base, now):
            issues['snapshot'].append(dict(action='snapshot', text='完整快照之后有新成交，需重新核对仓位'))
    if latest:
        clock = session.get(HoldingSnapshotTime, latest.id)
        context = session.get(HoldingSnapshotContext, latest.id)
        cutoff = min(snapshot_cutoff(latest.snapshot_date, clock.clock if clock else None), now.replace(tzinfo=None))
        asof = positions(session, latest.snapshot_date, cutoff, include_manual=False)
        quantities = {r['code']:r['quantity'] for r in json.loads(latest.rows_json)}
        codes = set(quantities)
        if context and context.complete:
            codes.update(asof['positions'])
        for code in sorted(codes - set(asof['invalid_codes'])):
            actual = quantities.get(code, 0)
            count = asof['positions'].get(code, {}).get('quantity', 0)
            if actual != count:
                label = str(latest.snapshot_date) + (f' {clock.clock}' if clock else ' 按日')
                issues['fills'].append(dict(code=code, action='snapshot', snapshot_id=latest.id,
                    text=f'{label} · 券商 {actual} 股，台账 {count} 股，请核对成交或股本变动'))
    if held and not expected:
        issues['quotes'].append(dict(action='sync', text='本地交易日历不足，无法确认应有的收盘日'))
    if held and expected:
        prices = {}
        for batch in chunks(list(held)):
            prices.update(session.exec(select(StockDailyQuote.stock_code, StockDailyQuote.close).where(
                StockDailyQuote.stock_code.in_(batch), StockDailyQuote.trade_date == expected)).all())
        factors = load_stock_factors(session, held, expected, expected)
        for code in held:
            missing = []
            if not positive_decimal(prices.get(code)):
                missing.append('收盘价')
            if (code, expected) not in factors:
                missing.append('复权因子')
            if missing:
                issues['quotes'].append(dict(code=code, action='sync', text=f'{expected} 缺少' + '、'.join(missing)))
    names = JournalService._stock_names(session, {r['code'] for group in issues.values() for r in group if 'code' in r})
    for group in issues.values():
        for r in group:
            if 'code' in r:
                r['name'] = names.get(r['code'], '')
    return dict(issues=issues, date=str(day), expected_close=expected, snapshot_date=latest.snapshot_date if latest else None,
                held=len(held), trades=len(trades))

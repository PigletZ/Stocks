"""Read-only ledger checks using local data. Missing evidence never creates transactions."""
import json
from datetime import datetime, time, timedelta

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
from .runtime_state import utc_now, get_preferences, RuntimeStore
from .system_service import expected_trade_date


def quote_gaps(session, held, expected):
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
            yield dict(code=code, action='sync', text=f'{expected} 缺少' + '、'.join(missing))


def sync_failed(store, local):
    for key in ('job-quotes', 'job-daily'):
        job = store.read(key) or {}
        try:
            finished = utc(datetime.fromisoformat(job['finished_at'])).astimezone(SH)
        except (KeyError, ValueError, TypeError):
            continue
        if (finished.date() == local.date() and time(15) <= finished.time() <= local.time()
                and job.get('status') in ('error', 'partial') and job.get('failed')):
            return True
    return False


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
    store = RuntimeStore()
    ready = get_preferences(store).data_ready_hour
    expected = expected_trade_date(market_days, now, ready)
    quote_state = 'empty'
    if held:
        quote_state = 'ready'
        if day in market_days and time(15) <= local.time() < time(ready):
            if not list(quote_gaps(session, held, day)):
                expected = day
            elif sync_failed(store, local):
                expected = day
                quote_state = 'failed'
            else:
                quote_state = 'waiting'
        if expected:
            issues['quotes'].extend(quote_gaps(session, held, expected))
        elif quote_state != 'waiting':
            issues['quotes'].append(dict(action='sync', text='本地交易日历不足，无法确认应有的收盘日'))
        if issues['quotes'] and quote_state != 'failed':
            quote_state = 'failed' if expected == day and sync_failed(store, local) else 'missing'
    base = holding_risk.complete_snapshot(session, day)
    latest = session.exec(holding_risk.snapshot_query().where(Snapshot.snapshot_date <= day).limit(1)).first()
    full = session.exec(holding_risk.snapshot_query().where(Snapshot.snapshot_date <= day,
        HoldingSnapshotContext.complete.is_(True)).limit(1)).first()
    if held or latest:
        if not base or (full and full.id != base.id):
            issues['snapshot'].append(dict(action='snapshot', text='缺少含总资产的完整持仓快照'))
        elif not market_days and base.snapshot_date < day:
            issues['snapshot'].append(dict(action='snapshot',
                text=f'最近完整快照为 {base.snapshot_date}，缺少交易日历，时效待核对'))
        elif market_days and base.snapshot_date < market_days[-1]:
            issues['snapshot'].append(dict(action='snapshot',
                text=f'最近完整快照为 {base.snapshot_date}，待补 {market_days[-1]} 的账户数据'))
        elif holding_risk.trades_after(session, base, now):
            issues['snapshot'].append(dict(action='snapshot', text='完整快照之后有新成交，需重新核对仓位'))
    if full:
        for code in holding_risk.valuation_gaps(full):
            issues['snapshot'].append(dict(code=code, action='snapshot', snapshot_id=full.id,
                text=f'{full.snapshot_date} 缺少市值和现价，无法核算仓位和盈亏'))
    # A newer partial image only provides extra evidence for the rows it actually covers.
    seen = set()
    for snapshot in [full, latest if latest and (not full or latest.id != full.id) else None]:
        if not snapshot:
            continue
        clock = session.get(HoldingSnapshotTime, snapshot.id)
        context = session.get(HoldingSnapshotContext, snapshot.id)
        cutoff = min(snapshot_cutoff(snapshot.snapshot_date, clock.clock if clock else None), now.replace(tzinfo=None))
        asof = positions(session, snapshot.snapshot_date, cutoff, include_manual=False)
        quantities = {r['code']:r['quantity'] for r in json.loads(snapshot.rows_json)}
        codes = set(quantities)
        if context and context.complete:
            codes.update(asof['positions'])
        for code in sorted(codes - set(asof['invalid_codes'])):
            actual = quantities.get(code, 0)
            count = asof['positions'].get(code, {}).get('quantity', 0)
            if actual != count and (code, actual, count) not in seen:
                seen.add((code, actual, count))
                label = str(snapshot.snapshot_date) + (f' {clock.clock}' if clock else ' 按日')
                issues['fills'].append(dict(code=code, action='snapshot', snapshot_id=snapshot.id,
                    text=f'{label} · 券商 {actual} 股，台账 {count} 股，请核对成交或股本变动'))
    names = JournalService._stock_names(session, {r['code'] for group in issues.values() for r in group if 'code' in r})
    for group in issues.values():
        for r in group:
            if 'code' in r:
                r['name'] = names.get(r['code'], '')
    return dict(issues=issues, date=str(day), expected_close=expected, snapshot_date=latest.snapshot_date if latest else None,
                held=len(held), trades=len(trades), quote_state=quote_state, ready_hour=ready)

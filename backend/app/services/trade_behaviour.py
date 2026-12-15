"""Reconstruct prior evidence and a fixed five-session observation window."""
from collections import defaultdict, deque
from datetime import time

from sqlmodel import select

from ..models import (HoldingReconciliationSnapshot as Snapshot, HoldingSnapshotContext as Account,
                      HoldingSnapshotTime as Clock, MarketDailyStat)
from .holding_reconciliation import snapshot_order
from .holding_scope import SH, utc
from .trade_fees import dec, money, state, lot_cost


def before_buys(trades, meta, matched):
    """FIFO inventory before each trade. Never use a later buy or snapshot."""
    lots = defaultdict(deque)
    invalid = set()
    last_sale = None
    result = {}
    for t in trades:
        day = utc(t.traded_at).astimezone(SH).date()
        code = t.stock_code
        queue = lots[code]
        fee_known = state(t, meta.get(t.id)) not in ('pending', 'estimated')
        if t.direction == 'buy':
            qty = sum(lot[0] for lot in queue)
            basis = sum(lot_cost(b, b.quantity - n, n) for n, b, _ in queue)
            result[t.id] = (qty if code not in invalid else None,
                            basis / qty if qty and code not in invalid and all(l[2] for l in queue) else None,
                            last_sale[1] if last_sale and last_sale[0] == day else False)
            queue.append([t.quantity, t, fee_known])
            continue
        remaining = t.quantity
        while remaining and queue:
            lot = queue[0]
            n = min(lot[0], remaining)
            remaining -= n
            lot[0] -= n
            if not lot[0]:
                queue.popleft()
        if remaining:
            invalid.add(code)
        sale = matched.get(t.id)
        last_sale = day, sale[2] < 0 if sale and sale[1] == 'confirmed' else None
    return result


def buy_evidence(session, trades, days, metadata, matched):
    previous = before_buys(trades, metadata, matched)
    markets = {r.stat_date: r for r in session.exec(select(MarketDailyStat).where(MarketDailyStat.stat_date.in_(days)))}
    assets = defaultdict(list)
    for snap, total in session.exec(select(Snapshot, Account.total_assets).join(
            Account, Account.snapshot_id == Snapshot.id).outerjoin(Clock, Clock.snapshot_id == Snapshot.id)
            .where(Snapshot.snapshot_date.in_(days), Account.complete == True, Account.total_assets > 0)
            .order_by(*snapshot_order())):
        assets[snap.snapshot_date].append((utc(snap.created_at), total))

    def describe(row, prev):
        qty, cost, loss = previous[row.id]
        timestamp = utc(row.traded_at)
        local = timestamp.astimezone(SH).time()
        market = markets.get(prev)
        breadth = None
        if market and market.up + market.down:
            breadth = money(100 * market.up / (market.up + market.down))
        total = next((v for saved, v in assets[prev] if saved <= timestamp), None)
        weight = money(100 * (qty + row.quantity) * row.price / total) if total and qty is not None else None
        return {'breadth': breadth, 'weak': breadth < 40 if breadth is not None else None,
                'weight': weight, 'heavy': weight >= 40 if weight is not None else None,
                'average_down': dec(row.price) < cost if cost else False if qty == 0 else None,
                'after_loss': loss, 'early': local < time(10),
                'repair': None, 'peak': None, 'trough': None, 'drawdown': None}

    return describe


def excursion(path):
    if not path or None in path:
        return {}
    peak = 0
    drawdown = 0
    for change in path:
        peak = max(peak, change)
        drawdown = max(drawdown, 100 * (peak - change) / (100 + peak))
    return {'peak': round(peak, 2), 'trough': round(min([0, *path]), 2), 'drawdown': round(drawdown, 2)}


def repeat_patterns(report):
    """Anonymous compiled groups only. Never pass trade notes, codes, size or money."""
    labels = {'entry_move': '相对昨收上涨至少5%时买入', 'average_down': '低于持仓成本加仓',
              'after_loss': '同日上一笔卖出亏损后买入', 'early': '10点前买入', 'weak': '前日上涨家数占涨跌家数不足40%时买入'}
    return [{'group': labels[g['key']], 'samples': g['count'], 'mean_5d_pct': g['mean'],
             'positive': g['positive']} for g in report.get('groups', [])
            if g['flag'] is True and g['key'] in labels and g['count'] >= 10]

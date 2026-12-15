"""A-share fee estimates. Preserve the rate snapshot used when a fill was saved."""
from decimal import Decimal, ROUND_HALF_UP
from collections import defaultdict, deque
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat
from sqlmodel import select

from ..models import TradeFeeRecord
from .runtime_state import RuntimeStore

PROFILE = 'journal-fee-profile'
PENDING_FEE = '成交截图导入 · 费用待补'
FeeMode = Literal['estimated', 'confirmed', 'pending']
CENT = Decimal('0.01')


class Rates(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    buy: FiniteFloat = Field(default=5, ge=0, le=30)
    sell: FiniteFloat = Field(default=5, ge=0, le=30)
    minimum: FiniteFloat = Field(default=5, ge=0, le=100)
    transfer: FiniteFloat = Field(default=0.1, ge=0, le=30)
    stamp: FiniteFloat = Field(default=5, ge=0, le=100)


def profile():
    return Rates.model_validate(RuntimeStore().read(PROFILE) or {})


def dec(value):
    return Decimal(str(value))


def money(value):
    return float(dec(value).quantize(CENT, rounding=ROUND_HALF_UP))


def estimate(price, quantity, direction, rates):
    base = dec(price) * quantity / 10000
    commission = max(dec(rates.minimum), base * dec(rates.buy if direction == 'buy' else rates.sell))
    parts = dict(commission=money(commission), transfer=money(base * dec(rates.transfer)),
                 stamp=money(base * dec(rates.stamp)) if direction == 'sell' else 0)
    return {**parts, 'total': money(sum(map(dec, parts.values()))), 'rates': rates.model_dump()}


def prepare(row, mode, rates=None):
    if mode == 'estimated':
        parts = estimate(row.price, row.quantity, row.direction, rates or profile())
        if dec(row.fee) != dec(parts['total']):
            raise ValueError('费用预估已变更，请刷新并核对交易费率')
        return parts
    if mode == 'pending' and row.fee != 0:
        raise ValueError('费用待补时请留空或填写 0')
    if dec(row.fee) != dec(money(row.fee)):
        raise ValueError('费用最多保留两位小数')


def records(session):
    return {r.trade_id: r for r in session.exec(select(TradeFeeRecord))}


def state(row, record):
    if record:
        return record.mode
    return 'pending' if row.note == PENDING_FEE else 'legacy'


def allocated(row, offset, shares):
    """Difference of cumulative cents. The final slice absorbs any rounding remainder."""
    def through(n):
        return (dec(row.fee) * n / row.quantity).quantize(CENT, rounding=ROUND_HALF_UP)
    return through(offset + shares) - through(offset)


def lot_cost(row, offset, shares):
    return dec(row.price) * shares + allocated(row, offset, shares)


def inventory(queue):
    quantity = sum(n for _, n in queue)
    basis = sum((lot_cost(b, b.quantity - n, n) for b, n in queue), Decimal(0))
    return {'quantity': quantity, 'basis': basis,
            'cost_price': float((basis / quantity).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP))
            if quantity else None}


def match_fifo(trades, metadata):
    """Chronological FIFO. The least certain fee on either side governs the exit."""
    lots, invalid, sales = defaultdict(deque), set(), {}
    for row in trades:
        code = row.stock_code
        queue = lots[code]
        if row.direction == 'buy':
            queue.append([row, row.quantity])
            continue
        needed, parts = row.quantity, []
        modes = {state(row, metadata.get(row.id))}
        pnl = Decimal(0)
        while needed and queue:
            entry, remaining = queue[0]
            used = min(needed, remaining)
            cost = lot_cost(entry, entry.quantity - remaining, used)
            net = dec(row.price) * used - allocated(row, row.quantity - needed, used) - cost
            parts.append((entry, used, cost, net))
            modes.add(state(entry, metadata.get(entry.id)))
            pnl += net
            needed -= used
            queue[0][1] -= used
            if remaining == used:
                queue.popleft()
        if needed:
            invalid.add(code)
        if code not in invalid:
            mode = 'pending' if 'pending' in modes else 'estimated' if 'estimated' in modes else 'confirmed'
            sales[row.id] = (parts, mode, money(pnl) if mode != 'pending' else None)
    return lots, sales, invalid


def valuation(position, price):
    if price is None:
        return {'unrealized_pnl': None, 'unrealized_pct': None}
    qty = position['quantity']
    total = dec(position['basis']) if 'basis' in position else dec(position['cost_price']) * qty
    gain = dec(price) * qty - total
    return {'unrealized_pnl': money(gain), 'unrealized_pct': money(gain * 100 / total) if total else None}

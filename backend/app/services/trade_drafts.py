"""Verified screenshot rows awaiting earlier fills. No OCR images or guessed buys."""
import hashlib
import json
from collections import defaultdict
from datetime import datetime

from sqlmodel import select

from ..models import TradeImportDraft as Draft, TradeJournal
from .holding_scope import utc
from .journal_service import JournalService
from .runtime_state import utc_now
from . import trade_fees as fees


def revision(*parts):
    data = json.dumps(parts, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def ledger_key(history, records):
    return sorted((r.id, signature(r), r.traded_at.isoformat(), r.fee, fees.state(r, records.get(r.id)))
                  for r in history)


def impact(code, history, additions, records):
    """Run the same FIFO as the ledger. New fills follow existing rows at equal times."""
    modes = {id(row): mode for row, mode, _ in additions}

    def balance(rows):
        ordered = sorted(rows, key=lambda r: (r.traded_at, r.id or 2**63))
        lots, _, invalid = fees.match_fifo(ordered, records)
        if code in invalid:
            return None
        queue = lots[code]
        pos = fees.inventory(queue)
        uncertain = any(modes.get(id(b), fees.state(b, records.get(b.id))) in ('pending', 'estimated')
                        for b, _ in queue)
        return dict(quantity=pos['quantity'], cost_price=pos['cost_price'], provisional=uncertain)

    return dict(before=balance(history), after=balance(history + [r for r, _, _ in additions]),
                fee=fees.money(sum(fees.dec(r.fee) for r, _, _ in additions)),
                estimated=sum(m == 'estimated' for m in modes.values()),
                pending=sum(m == 'pending' for m in modes.values()))


def signature(row):
    key = (row.stock_code, utc(row.traded_at).replace(microsecond=0).isoformat(),
           row.direction, float(row.price).hex(), row.quantity)
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


def signatures(session, codes):
    return dict(session.exec(select(Draft.signature, Draft.stock_code).where(Draft.stock_code.in_(codes))).all())


def pack(row, mode, parts):
    fields = row.model_dump(mode='json', exclude={'id', 'created_at'})
    return Draft(signature=signature(row), stock_code=row.stock_code,
                 fill_json=json.dumps([fields, mode, parts], ensure_ascii=False, allow_nan=False))


def unpack(draft):
    fields, mode, parts = json.loads(draft.fill_json)
    fields['traded_at'] = datetime.fromisoformat(fields['traded_at'])
    return TradeJournal(**fields), mode, parts


def groups(session, code=None):
    query = select(Draft)
    if code:
        query = query.where(Draft.stock_code == code)
    grouped = defaultdict(list)
    for draft in session.exec(query.order_by(Draft.stock_code, Draft.created_at, Draft.signature)):
        grouped[draft.stock_code].append(draft)
    if not grouped:
        return
    service = JournalService()
    records = fees.records(session)
    names = service._stock_names(session, set(grouped))
    history = defaultdict(list)
    for trade in session.exec(select(TradeJournal).where(TradeJournal.stock_code.in_(list(grouped)))):
        history[trade.stock_code].append(trade)
    for symbol, drafts in grouped.items():
        known = {signature(r) for r in history[symbol]}
        items, additions = [], []
        for draft in drafts:
            row, mode, parts = unpack(draft)
            duplicate = draft.signature in known
            if not duplicate:
                additions.append((row, mode, parts))
            items.append(dict(id=draft.signature, direction=row.direction, price=row.price, quantity=row.quantity,
                              traded_at=utc(row.traded_at).isoformat(), fee=row.fee, fee_mode=mode, duplicate=duplicate))
        problem = ''
        try:
            if symbol not in names:
                raise ValueError('股票代码已失效，请核对')
            if any(utc(r.traded_at) > utc_now() for r, _, _ in additions):
                raise ValueError('成交时间晚于当前时间')
            service._validate_rows(history[symbol] + [r for r, _, _ in additions])
        except ValueError as error:
            problem = str(error)
        view = dict(code=symbol, name=names.get(symbol), problem=problem, count=len(additions),
                    items=sorted(items, key=lambda row: row['traded_at']))
        if not problem:
            view['impact'] = impact(symbol, history[symbol], additions, records)
        view['revision'] = revision(view, ledger_key(history[symbol], records), [d.fill_json for d in drafts])
        yield view, drafts, additions


def confirm(session, code, ids, expected):
    service = JournalService()
    service._lock_history(session)
    group = next(groups(session, code), None)
    if not group or sorted(ids) != sorted(d.signature for d in group[1]):
        raise ValueError('待补记录已变化，请刷新核对')
    view, drafts, additions = group
    if view['revision'] != expected:
        raise ValueError('台账或待补记录已变化，本次未入账，请重新核对')
    if view['problem']:
        raise ValueError(view['problem'])
    service._insert_fills(session, additions)
    for draft in drafts:
        session.delete(draft)
    session.commit()
    return {'inserted': len(additions), 'duplicates': len(drafts) - len(additions)}


def discard(session, signature):
    JournalService._lock_history(session)
    draft = session.get(Draft, signature)
    if draft:
        session.delete(draft)
    session.commit()
    return {'deleted': draft is not None}

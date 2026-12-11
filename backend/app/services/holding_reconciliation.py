"""Confirmed broker holdings compared with the trade journal on the selected date."""
import hashlib
import json

from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import select

from ..models import HoldingReconciliationSnapshot, Stock
from .holding_scope import SH, positions, utc
from .runtime_state import utc_now


def snapshot_summaries(session):
    table = HoldingReconciliationSnapshot
    records = session.exec(select(table.id, table.snapshot_date, table.created_at,
        func.json_array_length(table.rows_json)).order_by(table.snapshot_date.desc(), table.id.desc()))
    return [{'id': identifier, 'date': str(day), 'saved_at': utc(created_at).isoformat(), 'count': count}
            for identifier, day, created_at, count in records]


def snapshot_view(session, snapshot):
    saved = json.loads(snapshot.rows_json)
    ledger = positions(session, snapshot.snapshot_date, include_manual=False)
    invalid = set(ledger['invalid_codes'])
    rows = []
    for entry in saved:
        code = entry['code']
        quantity = ledger['positions'].get(code, {}).get('quantity', 0) if code not in invalid else None
        rows.append({**entry, 'ledger_quantity': quantity,
                     'difference': entry['quantity'] - quantity if quantity is not None else None})
    return {'id': snapshot.id, 'date': str(snapshot.snapshot_date), 'saved_at': utc(snapshot.created_at).isoformat(),
            'items': rows}


def save_snapshot(session, day, items):
    if day > utc_now().astimezone(SH).date():
        raise ValueError('截图日期不能晚于今天')
    codes = {item.code for item in items}
    if len(codes) != len(items):
        raise ValueError('同一股票只保存一行，请核对截图范围或合计数量')
    names = dict(session.exec(select(Stock.code, Stock.name).where(Stock.code.in_(codes))).all())
    if unknown := codes - names.keys():
        raise ValueError('请核对未匹配的股票代码 ' + '、'.join(sorted(unknown)))
    payload = [item.model_dump(mode='json') for item in sorted(items, key=lambda row: row.code)]
    fingerprint = hashlib.sha256(json.dumps([str(day), payload], sort_keys=True, allow_nan=False).encode()).hexdigest()
    rows = [{**row, 'name': names[row['code']]} for row in payload]
    table = HoldingReconciliationSnapshot
    statement = insert(table).values(snapshot_date=day, fingerprint=fingerprint,
        rows_json=json.dumps(rows, ensure_ascii=False, allow_nan=False))
    session.exec(statement.on_conflict_do_nothing(index_elements=['fingerprint']))
    session.commit()
    snapshot = session.exec(select(table).where(table.fingerprint == fingerprint)).one()
    return snapshot_view(session, snapshot)

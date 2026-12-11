"""提醒关联的持仓范围；台账优先，手工持仓不回填历史。"""
from datetime import datetime, time, timedelta, timezone
from sqlmodel import select
from ..models import Holding, TradeJournal
from .runtime_state import utc_now

SH = timezone(timedelta(hours=8))
NOTE = '台账按当前已录入交易回算，历史页可能包含事后补录；手工持仓仅用于当日，有台账记录时以台账为准。'


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def cutoff_for(day, now=None):
    current = utc(now or utc_now())
    if day >= current.astimezone(SH).date():
        return current.replace(tzinfo=None)
    next_midnight = datetime.combine(day + timedelta(days=1), time.min, tzinfo=SH)
    return utc(next_midnight).replace(tzinfo=None)


def positions(session, day, now=None, *, include_manual=True):
    now = utc(now or utc_now())
    cutoff = min(now, datetime.combine(day+timedelta(days=1), time.min, tzinfo=SH).astimezone(timezone.utc))
    trades = session.exec(select(TradeJournal).where(TradeJournal.traded_at < cutoff.replace(tzinfo=None))
        .order_by(TradeJournal.traded_at, TradeJournal.id)).all()
    quantities, invalid, recorded = {}, set(), {}
    late = 0
    for row in trades:
        code = row.stock_code
        quantities.setdefault(code, 0)
        recorded[code] = max(recorded.get(code, utc(row.created_at)), utc(row.created_at))
        late += int(utc(row.created_at) >= cutoff)
        if isinstance(row.quantity, bool) or not isinstance(row.quantity, int) or row.quantity <= 0 or row.direction not in ('buy', 'sell'):
            invalid.add(code);continue
        quantities[code] += row.quantity if row.direction == 'buy' else -row.quantity
        if quantities[code] < 0:invalid.add(code)
    result = {code: {'quantity': qty, 'source': 'journal', 'as_of': str(day),
        'recorded_at': recorded[code].isoformat()} for code, qty in quantities.items() if qty > 0 and code not in invalid}
    manual = session.exec(select(Holding)).all() if include_manual else []
    excluded_manual = 0
    for row in manual:
        if row.stock_code in quantities:continue
        if day != now.astimezone(SH).date() or utc(row.updated_at) > now:
            excluded_manual += 1;continue
        if isinstance(row.quantity, bool) or not isinstance(row.quantity, int) or row.quantity <= 0:
            invalid.add(row.stock_code);continue
        result[row.stock_code] = {'quantity': row.quantity, 'source': 'manual', 'as_of': str(day),
            'recorded_at': utc(row.updated_at).isoformat()}
    return {'positions': result, 'count': len(result), 'invalid_codes': sorted(invalid),
        'excluded_manual': excluded_manual, 'late_entries': late, 'note': NOTE, 'captured_at': now.isoformat()}

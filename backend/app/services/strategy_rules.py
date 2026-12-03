"""按生效交易日读取策略参数，保留采纳和回退依据。"""
import json
from datetime import date, timedelta

from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from ..models import StrategyRuleVersion
from .etf_service import EtfService
from .holding_scope import SH, utc
from .runtime_state import utc_now


DEFAULT_RULES = {
    'history_days': 20, 'breakout_days': 10, 'amount_days': 10,
    'min_change_pct': 2, 'near_min_change_pct': 1.5, 'max_change_pct': 7,
    'min_amount': 100_000_000, 'min_amount_multiple': 1.5, 'max_average_distance_pct': 12,
}
TUNING = {
    'min_change_pct': (1.5, 2, 2.5, 3),
    'min_amount_multiple': (1.25, 1.5, 1.75, 2),
    'max_average_distance_pct': (10, 12, 14, 16),
}


def install_history(engine):
    StrategyRuleVersion.__table__.create(engine, checkfirst=True)
    with engine.begin() as connection:
        for operation in ('UPDATE', 'DELETE'):
            connection.exec_driver_sql(
                f"""CREATE TRIGGER IF NOT EXISTS strategy_rules_block_{operation.lower()}
                BEFORE {operation} ON strategy_rule_version BEGIN
                    SELECT RAISE(ABORT, 'Recorded strategy versions are immutable');
                END"""
            )


def parameters(rules):
    return {key: rules[key] for key in TUNING}


def compile_rules(changes):
    if set(changes) != set(TUNING) or any(changes[key] not in allowed for key, allowed in TUNING.items()):
        raise ValueError('策略参数超出可校准范围')
    result = {**DEFAULT_RULES, **changes}
    result['near_min_change_pct'] = result['min_change_pct'] - 0.5
    return result


def timeline(session):
    return session.exec(select(StrategyRuleVersion).order_by(StrategyRuleVersion.id.desc())).all()


def version_view(row):
    return {
        'id': row.id if row else 0, 'version': row.id + 1 if row else 1,
        'effective_on': row.effective_on.isoformat() if row else None,
        'created_at': utc(row.created_at).isoformat() if row else None,
        'parameters': json.loads(row.parameters_json) if row else parameters(DEFAULT_RULES),
        'action': row.action if row else 'baseline',
        'evidence': json.loads(row.evidence_json) if row else None,
    }


def as_of(rows, day):
    return next((row for row in rows if row.effective_on <= day), None)


def next_session(today, calendar=None):
    calendar = calendar or EtfService().cached_trade_dates
    start, end = today + timedelta(days=1), today + timedelta(days=16)
    year_end = date(start.year, 12, 31)
    cached = calendar(start, min(end, year_end))
    if cached is None:
        return None
    if not cached[0] and end > year_end:
        start = year_end + timedelta(days=1)
        cached = calendar(start, end)
    return min((day for day in cached[0] if start <= day <= end), default=None) if cached else None


def append_version(session, expected_id, changes, action, evidence, *, now=None, calendar=None):
    compile_rules(changes)
    today = utc(now or utc_now()).astimezone(SH).date()
    rows = timeline(session)
    latest = rows[0] if rows else None
    if expected_id != (latest.id if latest else 0):
        raise ValueError('策略版本已经变化，请刷新后再试')
    effective = next_session(today, calendar)
    if effective is None:
        raise ValueError('下一交易日尚未确认，暂不能生效')
    row = StrategyRuleVersion(previous_id=expected_id, effective_on=effective,
                              parameters_json=json.dumps(changes), action=action,
                              evidence_json=json.dumps(evidence, ensure_ascii=False, allow_nan=False))
    session.add(row)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise ValueError('策略版本已经变化，请刷新后再试') from None
    session.refresh(row)
    return version_view(row)

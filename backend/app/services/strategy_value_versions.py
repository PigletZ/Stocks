"""Dated value evidence. The first publication remains the signal of record."""
import json

from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import select

from ..models import DataRevision, StrategyValueRevision, StrategyValueRevisionCheck, StrategyValueSnapshot
from .holding_scope import utc


def latest_source_revision(session):
    return session.exec(select(func.max(DataRevision.id))).one() or 0


def mark_revision_check(session, day, revision_id):
    record = insert(StrategyValueRevisionCheck).values(trade_date=day, revision_id=revision_id)
    session.exec(record.on_conflict_do_update(index_elements=['trade_date'],
        set_={'revision_id': record.excluded.revision_id},
        where=StrategyValueRevisionCheck.revision_id < record.excluded.revision_id))


def snapshot_record(session, day, version=None):
    if day is None:
        return None
    if version == 1:
        return session.get(StrategyValueSnapshot, day)
    if version is not None:
        return session.get(StrategyValueRevision, (day, version))
    latest = session.exec(select(StrategyValueRevision).where(StrategyValueRevision.trade_date == day)
                          .order_by(StrategyValueRevision.version.desc()).limit(1)).first()
    return latest or session.get(StrategyValueSnapshot, day)


def version_options(session, day):
    first = StrategyValueSnapshot
    revisions = StrategyValueRevision
    def fields(model):
        return model.generated_at, func.json_array_length(model.payload_json, '$.items'), func.json_extract(
            model.payload_json, '$.report_period')
    original = session.exec(select(*fields(first)).where(first.trade_date == day)).first()
    if original is None:
        return []
    versions = [(1, *original), *session.exec(select(revisions.version, *fields(revisions))
                .where(revisions.trade_date == day).order_by(revisions.version.desc())).all()]
    return [{'version': version, 'generated_at': utc(recorded_at).isoformat(),
             'total': total, 'report_period': period}
            for version, recorded_at, total, period in sorted(versions, reverse=True)]


def append_snapshot(session, day, result, timestamp):
    previous = snapshot_record(session, day)
    payload = json.dumps(result, ensure_ascii=False, allow_nan=False)
    if previous is not None and (previous.payload_json == payload or
            value_evidence(json.loads(previous.payload_json)) == value_evidence(json.loads(payload))):
        return previous, False
    fields = {'trade_date': day, 'generated_at': timestamp.replace(tzinfo=None),
              'payload_json': payload}
    record = StrategyValueSnapshot(**fields) if previous is None else StrategyValueRevision(
        **fields, version=previous.version + 1)
    session.add(record)
    return record, True


def value_evidence(snapshot):
    result = {key: value for key, value in snapshot.items() if key != 'recovered'}
    if isinstance(result.get('repair'), dict):
        result['repair'] = {key: value for key, value in result['repair'].items() if key != 'study_codes'}
    return result


COMPARE_FIELDS = (
    ('close', '收盘价', 'price'), ('normalized_profit', '正常化盈利', 'money'),
    ('adjusted_ttm', '近 12 月扣非利润', 'money'), ('min_profit', '三年及近 12 月扣非利润最低值', 'money'),
    ('operating_cash_ttm', '近 12 月经营现金流', 'money'), ('min_annual_cash', '三年经营现金流最低值', 'money'),
    ('cash_coverage', '经营现金流覆盖', 'percent'), ('debt_ratio', '资产负债率', 'percent'),
    ('normalized_pe', '正常化市盈率', 'multiple'), ('peer_pe', '同行中位数', 'multiple'),
    ('peer_count', '可比同行', 'count'), ('discount', '相对同行折价', 'percent'),
    ('announced_on', '最近财报公告', 'text'),
)


def ranked_items(snapshot):
    return {row['code']: (rank, row) for rank, row in enumerate(snapshot['items'], 1)}


def company_evidence(snapshot, ranked, code):
    rank, company = ranked.get(code, (None, {}))
    state = snapshot.get('diagnostic', {}).get(code)
    measures = {**company, **(state or {}).get('metrics', {})}
    basis = snapshot.get('valuation_basis', {}).get(code)
    if basis:
        measures.setdefault('normalized_profit', basis[1])
        measures.setdefault('normalized_pe', basis[2])
    if state:
        reason = state['reason']
    else:
        reason = 'qualified' if rank else 'not_screened' if 'diagnostic' in snapshot else 'archived_excluded'
    tracking = snapshot.get('repair', {})
    row = next((row for row in [*tracking.get('items', []), *tracking.get('closed', [])] if row['code'] == code), {})
    return {'rank': rank, 'reason': reason,
            'repair': {key: row.get(key) for key in ('status', 'first_signal', 'confirmed_on', 'end_reason', 'risk')},
            'metrics': measures}


def compare_versions(session, day, from_version, to_version, code=None):
    records = [snapshot_record(session, day, version) for version in (from_version, to_version)]
    if any(row is None for row in records):
        return None
    before, after = [json.loads(row.payload_json) for row in records]
    previous, current = ranked_items(before), ranked_items(after)
    entered = current.keys() - previous.keys()
    left = previous.keys() - current.keys()

    def examples(codes, ranked):
        return [{'code': code, 'name': ranked[code][1].get('name') or code, 'rank': ranked[code][0]}
                for code in sorted(codes, key=lambda code: ranked[code][0])[:8]]

    company = None
    if code:
        old, new = company_evidence(before, previous, code), company_evidence(after, current, code)
        fields = [{'label': label, 'unit': unit, 'before': old['metrics'].get(key), 'after': new['metrics'].get(key)}
                  for key, label, unit in COMPARE_FIELDS
                  if old['metrics'].get(key) != new['metrics'].get(key)]
        company = {'code': code, 'before': {key: old[key] for key in ('rank', 'reason', 'repair')},
                   'after': {key: new[key] for key in ('rank', 'reason', 'repair')}, 'fields': fields}

    return {'date': str(day), 'from_version': from_version, 'to_version': to_version,
            'before': {'total': len(previous), 'report_period': before['report_period']},
            'after': {'total': len(current), 'report_period': after['report_period']},
            'entered': len(entered), 'left': len(left),
            'rank_changed': sum(previous[code][0] != current[code][0] for code in previous.keys() & current.keys()),
            'entered_examples': examples(entered, current), 'left_examples': examples(left, previous), 'company': company}

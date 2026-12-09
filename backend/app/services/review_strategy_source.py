"""Freeze the dated strategy evidence attached to a review observation."""
import hashlib
import json
from typing import Literal

from ..models import StrategyShortSnapshot
from .holding_scope import utc
from .strategy_value_versions import snapshot_record


StrategySourceKind = Literal['short', 'value', 'repair']


def source_payload(session, kind, day, code, version=None):
    record = session.get(StrategyShortSnapshot, day) if kind == 'short' else snapshot_record(session, day, version)
    if record is None:
        return None
    snapshot = json.loads(record.payload_json)
    repair = kind == 'repair'
    rows = snapshot.get('repair', {}).get('items', []) if repair else snapshot.get('items', [])
    row = next((item for item in rows if item['code'] == code and (not repair or item.get('first_signal'))), None)
    if row is None:
        return None
    payload = {'kind': kind, 'code': code, 'name': row.get('name') or code, 'date': day.isoformat()}
    if kind != 'short':
        payload['snapshot_version'] = record.version
    if kind == 'short':
        payload.update(rule_version=snapshot['rule_version'], recorded_at=utc(record.captured_at).isoformat(),
                       rank=row['rank'], metrics={key: row.get(key) for key in (
                           'daily_change_pct', 'amount_multiple', 'breakout_level', 'average_distance_pct',
                       )})
    elif kind == 'value':
        payload.update(rule_version=snapshot['rules']['version'], recorded_at=utc(record.generated_at).isoformat(),
                       rank=row.get('value_rank'), metrics={key: row.get(key) for key in (
                           'normalized_pe', 'peer_pe', 'discount', 'cash_coverage', 'debt_ratio',
                       )})
    else:
        evidence = row.get('evidence') or {}
        payload.update(rule_version=snapshot['rules']['version'], recorded_at=utc(record.generated_at).isoformat(),
                       rank=None, status=row.get('status'), first_signal=row['first_signal'],
                       confirmed_on=row.get('confirmed_on'), metrics={key: evidence.get(key) for key in (
                           'relative_return', 'discount_now', 'discount_narrowing', 'price_contribution',
                       )})
    return payload


def fingerprint(source):
    encoded = json.dumps(source, sort_keys=True, ensure_ascii=False, allow_nan=False).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def display_number(value, suffix='', scale=1, digits=2):
    return '待核对' if value is None else f'{value * scale:.{digits}f}{suffix}'


def strategy_draft(source):
    kind, metrics = source['kind'], source['metrics']
    if kind == 'short':
        reason = (f"短线量价转强正式榜第 {source['rank']} 名，规则 v{source['rule_version']}。"
                  f"复权日涨幅 {display_number(metrics['daily_change_pct'], '%')}，"
                  f"成交额为基准的 {display_number(metrics['amount_multiple'], ' 倍')}，"
                  f"突破位 {display_number(metrics['breakout_level'], ' 元')}。")
        criterion = '验证期收盘能否守住信号日突破位，按同一复权口径核对，并查看同期相对参考指数涨跌。'
    elif kind == 'value':
        reason = (f"价值观察规则 v{source['rule_version']}。"
                  f"正常化市盈率 {display_number(metrics['normalized_pe'], ' 倍')}，"
                  f"同行中位数 {display_number(metrics['peer_pe'], ' 倍')}，"
                  f"同行折价 {display_number(metrics['discount'], '%', 100)}，"
                  f"经营现金流覆盖扣非利润 {display_number(metrics['cash_coverage'], ' 倍')}。")
        if source['rank'] is not None:
            reason = f"价值榜第 {source['rank']} 名。" + reason
        criterion = '到期复核扣非利润和经营现金流是否仍符合入榜要求，并观察折价是否在盈利依据稳定时收窄。'
    else:
        reason = (f"估值修复首次触发于 {source['first_signal']}。"
                  f"相对同行涨幅 {display_number(metrics['relative_return'], ' 个百分点', 100)}，"
                  f"当前折价 {display_number(metrics['discount_now'], '%', 100)}，"
                  f"股价对折价收窄的贡献 {display_number(metrics['price_contribution'], ' 个百分点', 100)}。")
        if source['confirmed_on']:
            reason = f"确认于 {source['confirmed_on']}。" + reason
        criterion = '到期核对次日开盘起算的同行净超额、折价变化和股价贡献，并记录盈利走弱或同行估值回落等反证。'
    return {'source': source, 'fingerprint': fingerprint(source), 'reason': f"{source['date']} {reason}",
            'criterion': criterion, 'deadline_days': 3 if kind == 'short' else 20}

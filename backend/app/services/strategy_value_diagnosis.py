"""Read a stock's screening evidence from a dated valuation snapshot."""
import json
from datetime import date
from statistics import median

from sqlmodel import select

from ..models import FinCashflow, Stock, StrategyValueSnapshot
from .holding_scope import utc
from .strategy_value import annual_periods, required_periods, statement_rows, trailing
from .strategy_value_versions import snapshot_record


CHECKS = (
    ('min_profit', '三年及近 12 月扣非利润最低值', 'yuan', 'gt', 0),
    ('min_annual_cash', '最近三年经营现金流最低值', 'yuan', 'gt', 0),
    ('cash_coverage', '近 12 月经营现金流覆盖扣非', 'ratio', 'min', 'min_cash_coverage'),
    ('debt_ratio', '资产负债率', 'ratio', 'max', 'max_debt_ratio'),
    ('adjusted_profit_ratio', '扣非利润占归母净利润', 'ratio', 'min', 'min_adjusted_profit_ratio'),
    ('other_profit_ratio', '投资、估值及处置正收益占税前利润', 'ratio', 'max', 'max_investment_ratio'),
    ('peer_count', '可比同行', 'count', 'min', 'min_peer_count'),
    ('discount', '相对同行折价', 'ratio', 'min', 'min_discount'),
)


def read_checks(metrics, rules):
    rows = []
    for key, label, unit, operation, rule in CHECKS:
        actual = metrics.get(key)
        limit = rules.get(rule) if isinstance(rule, str) else rule
        passed = None
        if actual is not None and limit is not None:
            passed = {'gt': actual > limit, 'min': actual >= limit, 'max': 0 <= actual <= limit}[operation]
        rows.append({'label': label, 'actual': actual, 'limit': limit, 'unit': unit, 'operation': operation, 'passed': passed})
    return rows


def legacy_diagnosis(session, stock, record, snapshot, company):
    """Recover only metrics supported by original archives and unchanged statements."""
    code = stock.code
    metrics = dict(company or {})
    basis = snapshot.get('valuation_basis', {})
    if code in basis:
        industry, normalized, pe = basis[code]
        peer_values = [values[2] for peer, values in basis.items() if peer != code and values[0] == industry]
        peer_pe = median(peer_values) if peer_values else None
        metrics.update(normalized_profit=normalized, normalized_pe=pe, peer_pe=peer_pe, peer_count=len(peer_values),
                       discount=1 - pe / peer_pe if peer_pe else None)
    period = date.fromisoformat(snapshot['report_period'])
    days = required_periods(period)
    cached = statement_rows(session, FinCashflow, (FinCashflow.n_cashflow_act,), [code], min(days),
                            record.trade_date, cutoff=record.generated_at).get(code, {})
    flows = {day: row[1] for day, row in cached.items() if row[1] is not None}
    annual = annual_periods(period)
    if all(day in flows for day in annual):
        metrics['min_annual_cash'] = min(flows[day] for day in annual)
    if all(day in flows for day in days):
        cash = trailing(flows, period)
        metrics['operating_cash_ttm'] = cash
        earnings = metrics.get('adjusted_ttm')
        if earnings and earnings > 0:
            metrics['cash_coverage'] = cash / earnings
    reason = 'qualified' if company else 'cash' if metrics.get('min_annual_cash', 1) <= 0 else 'archived_excluded'
    return {'reason': reason, 'metrics': metrics}


def diagnose_value(session, code, target=None, version=None):
    stock = session.exec(select(Stock).where(Stock.code == code)).first()
    if stock is None:
        return None
    day = target or session.exec(select(StrategyValueSnapshot.trade_date)
                                .order_by(StrategyValueSnapshot.trade_date.desc()).limit(1)).first()
    record = snapshot_record(session, day, version)
    identity = {'stock': {'code': code, 'name': stock.name}, 'date': str(target) if target else None}
    if record is None:
        return {**identity, 'status': 'snapshot_missing'}
    snapshot = json.loads(record.payload_json)
    company = next((row for row in snapshot['items'] if row['code'] == code), None)
    evidence = snapshot.get('diagnostic', {}).get(code)
    exact = evidence is not None
    if evidence is None:
        if 'diagnostic' in snapshot:
            evidence = {'reason': 'not_screened', 'metrics': {}}
        else:
            evidence = legacy_diagnosis(session, stock, record, snapshot, company)
    metrics = evidence['metrics']
    return {**identity, 'date': str(record.trade_date), 'status': 'ready', 'report_period': snapshot['report_period'],
            'version': record.version,
            'generated_at': utc(record.generated_at).isoformat(), 'listed': company is not None,
            'rank': company.get('value_rank') if company else None,
            'exact': exact, 'reason': evidence['reason'], 'metrics': {key: metrics.get(key) for key in (
                'close', 'pe_ttm', 'normalized_pe', 'normalized_profit', 'peer_pe', 'discount', 'operating_cash_ttm',
            )}, 'checks': read_checks(metrics, snapshot['rules'])}

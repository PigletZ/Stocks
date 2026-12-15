"""Private holding dashboard. A GET only inspects local evidence, never calls Kimi."""
import hashlib
import json
import threading
from datetime import datetime, time, timedelta

from sqlmodel import select

from ..models import Holding, TradeJournal, StockDailyQuote
from . import holding_risk as rules
from .holding_reconciliation import scenarios, row_value
from ..models import HoldingSnapshotContext, HoldingSnapshotTime, HoldingAuditHistory
from .etf_service import EtfService
from .holding_scope import SH, positions, utc
from .journal_service import PENDING_FEE
from .minute_budget import capability
from .price_basis import load_stock_factors
from .review_ai import AuditBusy, request_audit
from .kimi_models import resolve_model
from .review_records import chunks
from .runtime_state import RuntimeStore, utc_now
from .short_term import iso, monitoring_scope, preferences
from .short_term_coverage import planned_windows


def buy_notes(session, held, now):
    """Last annotated buy in the current position cycle, never a previously closed one."""
    notes = {}
    for batch in chunks(list(held)):
        quantities = {}
        rows = session.exec(select(TradeJournal).where(TradeJournal.stock_code.in_(batch),
            TradeJournal.traded_at < utc(now).replace(tzinfo=None)).order_by(TradeJournal.traded_at, TradeJournal.id))
        for row in rows:
            code = row.stock_code
            quantities[code] = quantities.get(code, 0) + (row.quantity if row.direction == 'buy' else -row.quantity)
            if not quantities[code]:
                notes.pop(code, None)
            elif row.direction == 'buy' and row.note and row.note not in (PENDING_FEE, '成交截图核对导入'):
                notes[code] = row.note.strip()[:500]
        for row in session.exec(select(Holding).where(Holding.stock_code.in_(batch))):
            if held[row.stock_code]['source'] == 'manual' and row.note:
                notes[row.stock_code] = row.note.strip()[:500]
    return notes


def daily_context(session, scope, dates):
    if not dates:
        return {}, []
    held = scope['holdings']
    quotes = {}
    for batch in chunks(list(held)):
        rows = session.exec(select(StockDailyQuote).where(StockDailyQuote.stock_code.in_(batch),
                                                          StockDailyQuote.trade_date.in_(dates)))
        quotes.update({(r.stock_code, r.trade_date): r for r in rows})
    factors = load_stock_factors(session, held, dates[0], dates[-1])
    return quotes, rules.close_risks(session, scope, dates, quotes, factors)


def risk_changes(current, previous):
    """Compare only like-for-like, available observations. Missing does not mean resolved."""
    before = {(item['subject'], item['mode'], item['kind']): item for item in previous}
    result = {}
    for item in current:
        old = before.get((item['subject'], item['mode'], item['kind']))
        if not old or not (old['active'] or item['active']):
            continue
        if not old['active']:
            label = '新触发'
        elif not item['active']:
            label = '已解除'
        elif item['level'] > old['level']:
            label = '升级'
        elif item['level'] < old['level']:
            label = '缓解'
        else:
            label = '持续'
        result.setdefault(item['subject'], []).append({
            'mode': item['mode'], 'name': item['snapshot']['risk'], 'change': label,
            'previous': old['snapshot']['observed_at'], 'current': item['snapshot']['observed_at']})
    return result


def dashboard(session, now=None, etf=None, policy=None):
    now = utc(now or utc_now())
    day = now.astimezone(SH).date()
    config = preferences()
    scope = monitoring_scope(session, day, config, now)
    held = scope['holdings']
    booked = positions(session, day, now)
    policy = policy or capability(session, now=now)
    period = policy.get('period_minutes')
    latest, weights = rules.account_snapshot(session, day, now)
    account = session.get(HoldingSnapshotContext, latest.id) if latest else None
    broker_rows = {r['code']: r for r in json.loads(latest.rows_json)} if latest else {}
    result = {'date': str(day), 'enabled': config.enabled, 'include_holdings': config.include_holdings,
              'invalid': booked['invalid_codes'], 'count': booked['count'], 'period': period,
              'next_at': policy.get('next_request_at') if config.enabled else None,
              'snapshot_date': str(latest.snapshot_date) if latest else None, 'items': [],
              'unmatched': sorted(code for code, (qty, _) in weights.items() if qty and
                  booked['positions'].get(code, {}).get('quantity') != qty)}
    if not held:
        return result
    base = rules.complete_snapshot(session, day)
    clock = session.get(HoldingSnapshotTime, base.id) if base else None
    result.update(last_complete=str(base.snapshot_date) if base else None,
                  captured_time=clock.clock if clock else None)
    calendar = (etf or EtfService()).cached_trade_dates(day - timedelta(days=100), day)
    days = calendar[0] if calendar else []
    cutoff = now.replace(tzinfo=None)
    closed = [d for d in days if rules.time_utc(d, time(15)) <= cutoff][-22:]
    result['remind_snapshot'] = day in days and (not latest or not base or base.id != latest.id
                                                or bool(rules.valuation_gaps(base)))
    selected = set(scope['codes'][:config.max_stocks]) & set(held) if config.enabled else set()
    series = rules.samples(session, selected, day, now, period) if period in (1, 30) else {}
    due = []
    if day in days and period in (1, 30):
        due = [w for w in planned_windows(day, period, policy.get('planned_times') or [])
               if w + timedelta(minutes=2) <= cutoff]
    quotes, checks = daily_context(session, scope, closed[-21:])
    earlier = [d for d in days if d < day]
    prior = earlier[-1] if earlier and day in days else None
    prior_bars = rules.raw_day_bars(session, held, [prior]) if prior else {}
    checks.extend(rules.intraday_risks(session, scope, day, calendar, series))
    checks.extend(rules.concentration(session, scope, day, account=(latest, weights)))
    previous = daily_context(session, scope, closed[:-1])[1] if len(closed) > 2 else []
    prior_series = {code: rows[:-1] for code, rows in series.items() if len(rows) > 1}
    previous.extend(rules.intraday_risks(session, scope, day, calendar, prior_series))
    changes = risk_changes(checks, previous)
    estimates, result['estimate_note'] = rules.projected_weights(session, base, booked, series, now, due, prior)
    notes = buy_notes(session, held, now)
    for code, holding in held.items():
        sample = series.get(code, [None])[-1]
        if not config.enabled:
            state = '监控已暂停'
        elif code not in selected:
            state = '超出数量上限'
        elif not calendar or period not in (1, 30):
            state = '日历或额度待确认'
        elif day not in days:
            state = '非交易日'
        elif sample is None:
            state = '未取得当日样本' if due else '等待首次采样'
        elif due and sample.bar_time < due[-1]:
            state = '缺少最近样本'
        else:
            state = '已取得样本'
        quantity, weight = weights.get(code, (None, None))
        broker = broker_rows.get(code, {})
        if broker.get('quantity') != holding['quantity']:
            broker = {}
        old = prior_bars.get((code, prior))
        previous = quotes.get((code, prior))
        low = old[2] if old and previous and old[3] == rules.positive_decimal(previous.close) else None
        history = [d for d in closed if quotes.get((code, d)) and quotes[code, d].close]
        last_day = history[-1] if history else None
        facts = [item for item in checks if item['subject'] == code]
        signals = [{'id': i['mode'] + '-' + i['kind'], 'name': i['snapshot']['risk'],
                    'level': i['level'], 'rule': i['snapshot']['rule'], 'active': i['active'],
                    'time': i['snapshot']['observed_at'], 'value': round(float(i['snapshot']['actual']), 2),
                    'unit': i['snapshot']['unit']} for i in facts]
        result['items'].append({
            'code': code, 'name': scope['names'].get(code, code), 'source': holding['source'],
            'estimate': estimates.get(code), 'changes': changes.get(code, []),
            'quantity': holding['quantity'], 'weight': round(float(weight), 2) if quantity == holding['quantity'] else None,
            'prior_low': float(low) if low else None, 'prior_date': str(prior) if low else None,
            'scenarios': scenarios(row_value(broker), account.total_assets)
            if broker and account and account.complete and weight is not None else [],
            'broker_price': broker.get('quote_price'), 'broker_cost': broker.get('cost_price'),
            'sample_time': iso(sample.bar_time) if sample else None, 'price': float(sample.close) if sample else None,
            'state': state, 'selected': code in selected, 'closed': str(last_day) if last_day else None,
            'expected_close': str(closed[-1]) if closed else None,
            'close': quotes[code, last_day].close if last_day else None,
            'reason': notes.get(code, ''), 'checks': signals})
    result['items'].sort(key=lambda item: (-max((i['level'] for i in item['checks'] if i['active']), default=0),
                                           item['code']))
    return result


_lock = threading.Lock()


def audit(session, code, reason, include_patterns=False):
    if not reason.strip():
        raise ValueError('请填写原买入依据，不根据价格倒推理由。')
    if not _lock.acquire(blocking=False):
        raise AuditBusy('已有持仓复核在进行，请稍后重试。')
    try:
        board = dashboard(session)
        row = next((r for r in board['items'] if r['code'] == code), None)
        if not row:
            raise ValueError('该股票已不在持仓监控范围，请刷新。')
        # Allowlist: never include broker/account data, position size, cost or unrelated notes.
        facts = [{'id': 'thesis', 'code': code, 'name': row['name'], 'original_reason': reason.strip()},
                 {'id': 'quotes', **{k: row[k] for k in ('sample_time', 'price', 'closed', 'close', 'expected_close', 'state')}}]
        facts.extend(i for i in row['checks'] if i['id'] != 'close-risk_weight')
        if not row['closed'] and not row['sample_time']:
            raise ValueError('没有可核对的行情，请等待收盘资料或下一次采样。')
        context = {'as_of': board['date'], 'facts': facts,
                   'task': '复核原买入理由，分清哪些前提受到反证、哪些仍需验证。active 表示风险触发，未提供的检查均未知。'}
        if include_patterns:
            from .trade_analysis import analyze
            from .trade_behaviour import repeat_patterns
            patterns = repeat_patterns(analyze(session))
            if patterns:
                facts.append({'id': 'patterns', 'name': '买入行为汇总', 'groups': patterns})
                context['task'] += ('关联历史重复行为和本次依据，样本可能重叠。五日涨跌为未扣费复权观察，'
                                    '不等于实际盈亏。不可据此断言本次存在相同行为或情绪问题。')
        model = resolve_model(refresh=True)
        fingerprint = hashlib.sha256(json.dumps([context, model, 1], sort_keys=True).encode()).hexdigest()
        store = RuntimeStore()
        key = 'holding-audit-' + code
        old = store.read(key) or {}
        if old.get('fingerprint') == fingerprint and old.get('result'):
            return {**old, 'cached': True}
        if old.get('created_at') and utc_now() - datetime.fromisoformat(old['created_at']) < timedelta(seconds=120):
            raise AuditBusy('刚完成复核，证据已变更，请两分钟后再试。')
        result = request_audit(context, model=model)
        labels = {'thesis': '买入理由', 'quotes': '行情覆盖'}
        labels.update({f['id']: ('盘中' if f['id'].startswith('intraday-') else '收盘') + ' · ' + f['name']
                       for f in facts[2:] if f['id'] != 'patterns'})
        if facts[-1]['id'] == 'patterns':
            labels['patterns'] = '历史行为汇总'
        record = {'model': model, 'fingerprint': fingerprint, 'result': result, 'created_at': utc_now().isoformat(),
                  'labels': labels}
        archive = {**record, 'facts': facts}
        session.add(HoldingAuditHistory(code=code, reason=reason.strip(),
            created_at=datetime.fromisoformat(record['created_at']).replace(tzinfo=None),
            report_json=json.dumps(archive, ensure_ascii=False)))
        session.commit()
        store.write(key, record)
        return {**record, 'cached': False}
    finally:
        _lock.release()

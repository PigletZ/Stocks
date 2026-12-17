"""Read-only review of the user's original plans, locally stored trades and end-of-day evidence."""
import json
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Optional

from fastapi import HTTPException
from pydantic import BaseModel, Field, ConfigDict, FiniteFloat, StrictInt
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from ..models import (DecisionPlan, Stock, TradeJournal, MarketDailyStat, StockDailyQuote, SectorDaily, WatchlistItem,
                      StrategyShortSnapshot, StrategyValueSnapshot, FinIncome, FinBalance, FinCashflow)
from . import account_returns, holding_dashboard, trade_analysis
from .holding_scope import SH, utc, positions
from .runtime_state import utc_now


class PlanInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    code: str = Field(pattern=r'^[0-9]{6}$')
    previous: StrictInt = Field(ge=0)
    thesis: str = Field(min_length=1, max_length=400)
    trigger: str = Field(min_length=1, max_length=200)
    invalidation: str = Field(min_length=1, max_length=200)
    until: date
    ceiling: Optional[FiniteFloat] = Field(default=None, strict=True, gt=0, le=1000000)
    floor: Optional[FiniteFloat] = Field(default=None, strict=True, gt=0, le=1000000)
    max_weight: Optional[FiniteFloat] = Field(default=None, strict=True, gt=0, le=100)
    max_shares: Optional[StrictInt] = Field(default=None, gt=0, le=1000000000)


def save_plan(session, body, now=None, retire=False):
    now = utc(now or utc_now())
    code = body.code
    last = session.exec(select(DecisionPlan).where(DecisionPlan.code == code)
                        .order_by(DecisionPlan.id.desc()).limit(1)).first()
    if (last.id if last else 0) != body.previous:
        raise HTTPException(409, '计划已有新版本，请刷新核对')
    if retire:
        if not last or last.retired:
            raise HTTPException(409, '计划已经结束')
        content = last.content
    else:
        if not session.exec(select(Stock.id).where(Stock.code == code)).first():
            raise HTTPException(422, '本地股票列表未找到该代码')
        if body.until < now.astimezone(SH).date():
            raise HTTPException(422, '计划复核日不能早于今天')
        if body.floor and body.ceiling and body.floor >= body.ceiling:
            raise HTTPException(422, '失效价应低于买入上限')
        content = body.model_dump_json(exclude={'previous', 'code'})
    record = DecisionPlan(code=code, previous=body.previous, content=content,
                          created_at=now.replace(tzinfo=None), retired=retire)
    session.add(record)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, '计划已更新，请刷新核对')
    return {'id': record.id}


def plans(session, now, code=None):
    query = select(DecisionPlan).where(DecisionPlan.created_at <= utc(now).replace(tzinfo=None))
    if code:
        query = query.where(DecisionPlan.code == code)
    return [dict(id=p.id, code=p.code, saved=utc(p.created_at).isoformat(), retired=p.retired,
                 **json.loads(p.content)) for p in session.exec(query.order_by(DecisionPlan.id.desc()))]


def price_checks(plan, price, quantity, weight, buying=False):
    flags = []
    if buying and plan['ceiling'] and price > plan['ceiling']:
        flags.append('超过买入价上限')
    if plan['floor'] and price is not None and price <= plan['floor']:
        flags.append('触及失效价')
    if plan['max_shares'] and quantity is not None and quantity > plan['max_shares']:
        flags.append('超过股数上限')
    if plan['max_weight'] and weight is not None and weight > plan['max_weight']:
        flags.append('超过仓位上限')
    return flags


def discipline(session, history, now, report):
    by_code = defaultdict(list)
    for p in history:
        by_code[p['code']].append(p)
    quantities = defaultdict(int)
    invalid, rows = set(), []
    analysis = {r['id']: r for r in report['items']}
    for t in session.exec(select(TradeJournal).where(TradeJournal.traded_at <= utc(now).replace(tzinfo=None))
                          .order_by(TradeJournal.traded_at, TradeJournal.id)):
        code = t.stock_code
        quantities[code] += t.quantity if t.direction == 'buy' else -t.quantity
        if quantities[code] < 0:
            invalid.add(code)
        if t.id not in analysis:
            continue
        r = analysis[t.id]
        if t.direction != 'buy':
            continue
        # Plans must precede the fill, even when the fill was imported much later.
        p = next((v for v in by_code[code] if datetime.fromisoformat(v['saved']) < utc(t.traded_at)), None)
        flags, gaps = [], []
        if not p or p['retired']:
            flags.append('无事前计划')
        elif r['day'] > p['until']:
            flags.append('计划已到期')
        else:
            qty = quantities[code] if code not in invalid else None
            flags.extend(price_checks(p, t.price, qty, r.get('weight'), True))
            if p['max_weight'] and r.get('weight') is None:
                gaps.append('缺成交前已记录的前日资产或股数')
            if p['max_shares'] and qty is None:
                gaps.append('台账股数异常')
            if p['floor']:
                saved = datetime.fromisoformat(p['saved']).astimezone(SH)
                first = saved.date() + timedelta(days=int(saved.time() >= time(15)))
                prior = session.exec(select(StockDailyQuote.trade_date).where(
                    StockDailyQuote.stock_code == code, StockDailyQuote.trade_date >= first,
                    StockDailyQuote.trade_date < date.fromisoformat(r['day']),
                    StockDailyQuote.close > 0, StockDailyQuote.close <= p['floor']).limit(1)).first()
                if prior:
                    flags.append('计划期曾收盘触及失效价后再买入')
        rows.append(dict(id=t.id, code=code, name=r['name'], day=r['day'], plan=p['id'] if p else None,
                         flags=flags, gaps=gaps, after=r['after'][2], net=r.get('net_return')))
    return list(reversed(rows))


def exposure(session, board):
    items = board['items']
    result = dict(reason='需要全仓一致的当日完整快照或有效的同一时点采样', scenarios=[])
    if not items or board['invalid'] or board['unmatched'] or len(items) != board['count']:
        return result
    estimated = all(r['estimate'] for r in items)
    if not estimated and (board['snapshot_date'] != board['date'] or board.get('last_complete') != board['date']
                          or any(r['weight'] is None for r in items)):
        return result
    weights = {r['code']: (r['estimate'] if estimated else r)['weight'] for r in items}
    total = round(sum(weights.values()), 2)
    if total > 100.05:
        return result
    sector = defaultdict(float)
    for stock in session.exec(select(Stock).where(Stock.code.in_(list(weights)))):
        if stock.industry:
            sector[stock.industry] += weights[stock.code]
    top = max(items, key=lambda r: weights[r['code']])
    leader = max(sector, key=sector.get) if sector else None
    return dict(reason=None, estimated=estimated, total=total, largest=top['name'], weight=weights[top['code']],
                industry=leader, industry_weight=round(sector[leader], 2) if leader else None,
                industry_missing=round(total - sum(sector.values()), 2),
                scenarios=[dict(shock=n, impact=round(total * n / 100, 2)) for n in (-3, -5, -10)])


def cockpit(session, now=None):
    now = utc(now or utc_now())
    board = holding_dashboard.dashboard(session, now)
    history = plans(session, now)
    latest = {}
    for p in history:
        latest.setdefault(p['code'], p)
    for item in board['items']:
        p = latest.get(item['code'])
        item['plan'] = None if not p or p['retired'] else p['id']
        item['deviations'] = []
        sample = item['sample_time']
        if sample:
            item['age'] = max(0, int((now - utc(datetime.fromisoformat(sample.replace('Z','+00:00')))).total_seconds() / 60))
        if not item['plan']:
            item['deviations'] = ['持仓尚无计划']
        elif p['until'] < board['date']:
            item['deviations'] = ['到期仍持有，请复核']
        else:
            # Only observations after plan creation count as breaches.
            saved = datetime.fromisoformat(p['saved'])
            mark = None
            if sample and utc(datetime.fromisoformat(sample.replace('Z','+00:00'))) >= saved:
                mark = item['price']
            elif item['closed'] and datetime.combine(date.fromisoformat(item['closed']), time(15), SH) >= saved:
                mark = item['close']
            weight = (item['estimate'] or item)['weight']
            item['deviations'] = price_checks(p, mark, item['quantity'], weight)
            if p['max_weight'] and weight is None:
                item['deviations'].append('仓位待核对')
            if p['floor'] and mark is None:
                item['deviations'].append('等待计划后的行情')
    return dict(date=board['date'], period=board['period'], enabled=board['enabled'],
                snapshot=board.get('last_complete'), items=board['items'], invalid=board['invalid'],
                unmatched=board['unmatched'], exposure=exposure(session, board), history=history)

def execution_summary(session, now=None):
    now = utc(now or utc_now())
    report = trade_analysis.analyze(session, now)
    rows = discipline(session, plans(session, now), now, report)
    groups = []
    for label, subset in (
        ('无事前计划', [r for r in rows if '无事前计划' in r['flags']]),
        ('有计划但有偏差', [r for r in rows if r['flags'] and '无事前计划' not in r['flags']]),
        ('未发现数值偏差', [r for r in rows if not r['flags'] and not r['gaps']]),
        ('资料不足', [r for r in rows if r['gaps'] and not r['flags']]),
    ):
        groups.append(dict(label=label, total=len(subset), after=trade_analysis.summary([r['after'] for r in subset]),
                           net=trade_analysis.summary([r['net'] for r in subset])))
    sells = [r for r in report['items'] if r['direction'] == 'sell' and r.get('pnl') is not None]
    durations = [trade_analysis.summary([r['days'] for r in sells if r['pnl'] * sign > 0]) for sign in (1, -1)]
    return dict(items=rows, groups=groups, durations=durations)


def previous_ranking(session, previous, day):
    record = session.get(StrategyShortSnapshot, previous) if previous else None
    if not record or utc(record.captured_at) >= datetime.combine(day, time(9, 30), SH):
        return None
    rows = json.loads(record.payload_json)['items'][:5]
    prices = dict(session.exec(select(StockDailyQuote.stock_code, StockDailyQuote.change_pct).where(
        StockDailyQuote.trade_date == day, StockDailyQuote.stock_code.in_([r['code'] for r in rows]))).all())
    return [dict(code=r['code'], name=r.get('name') or r['code'], move=prices.get(r['code'])) for r in rows]


def disclosures(session, day, end, held):
    watched = session.exec(select(WatchlistItem.stock_code).where(
        WatchlistItem.created_at <= end.replace(tzinfo=None)))
    codes = list(held | set(watched))
    if not codes:
        return []
    events = defaultdict(list)
    for table, label in ((FinIncome, '利润表'), (FinBalance, '资产负债表'), (FinCashflow, '现金流量表')):
        for start in range(0, len(codes), 400):
            query = select(table.stock_code, table.end_date).where(table.f_ann_date == day,
                table.end_date <= day, table.stock_code.in_(codes[start:start+400]))
            for code, period in session.exec(query):
                events[code, period].append(label)
    return [dict(code=code, period=period, tables=labels) for (code, period), labels in sorted(events.items())]


def briefing(session, day, now=None):
    now = utc(now or utc_now())
    if day > account_returns.closed_through(now):
        raise HTTPException(422, '请选择已收盘日期')
    end = min(now, datetime.combine(day, time.max, SH).astimezone(now.tzinfo))
    calendar, _ = account_returns.trading_days(day - timedelta(days=35), day)
    previous = calendar[-2] if len(calendar) >= 2 and calendar[-1] == day else None
    stat = session.exec(select(MarketDailyStat).where(MarketDailyStat.stat_date == day)).first()
    report = trade_analysis.analyze(session, end)
    trades = [r for r in report['items'] if r['day'] == str(day)]
    history = plans(session, end)
    buys = {r['id']: r for r in discipline(session, history, end, report) if r['day'] == str(day)}
    current = {}
    for p in history:
        current.setdefault(p['code'], p)
    held = positions(session, day, end, include_manual=False)
    codes = set(held['positions'])
    close = {r.stock_code: r.close for r in session.exec(select(StockDailyQuote).where(
        StockDailyQuote.trade_date == day, StockDailyQuote.stock_code.in_(list(codes))))} if codes else {}
    follow = []
    for code in sorted(codes | {p['code'] for p in current.values() if not p['retired'] and p['until'] >= str(day)}):
        p = current.get(code)
        reasons = []
        if not p or p['retired']:
            reasons.append('无有效计划')
        else:
            if p['until'] <= str(day):
                reasons.append('已到复核日')
            if code in codes:
                reasons.extend(price_checks(p, close.get(code) if datetime.fromisoformat(p['saved']) <=
                    datetime.combine(day, time(15), SH) else None, held['positions'][code]['quantity'], None))
        if code in codes and not close.get(code):
            reasons.append('收盘价待补')
        follow.append(dict(code=code, held=code in codes, reasons=reasons, watch=p['invalidation']
                           if p and not p['retired'] else None))
    from .short_term import current_events
    alerts = [r for mode in ('close', 'intraday') for r in current_events(session, day, mode)
              if r.active and r.notify and r.subject in codes]
    returns = account_returns.report(session, end)
    account = next((r for r in returns['days'] if r['day'] == day), {})
    diff = []
    if previous:
        prev_end = datetime.combine(previous, time.max, SH)
        before = {r['code']: r for r in account_returns.contributions(session, prev_end, previous)}
        for r in returns['contributions'] if returns['mark_day'] == day else []:
            old = before.get(r['code'], {'pnl': 0})
            if old.get('quantity') or r['quantity'] or any(t['code'] == r['code'] for t in trades):
                pnl = None if r['pnl'] is None or old['pnl'] is None else round(r['pnl'] - old['pnl'], 2)
                diff.append(dict(code=r['code'], name=r['name'], pnl=pnl,
                                 estimated=bool(old.get('estimated') or r['estimated'] or r['legacy'])))
    short = session.get(StrategyShortSnapshot, day)
    value = session.get(StrategyValueSnapshot, day)
    ranking = json.loads(short.payload_json)['items'] if short else []
    value_data = json.loads(value.payload_json) if value else {}
    repair = value_data.get('repair') or {}
    industry = session.exec(select(SectorDaily).where(SectorDaily.trade_date == day,
        SectorDaily.sector_type == 'industry').order_by(SectorDaily.change_pct.desc()).limit(3)).all()
    def names(rows):
        return [dict(code=r['code'], name=r.get('name') or r['code']) for r in rows[:5]]
    return dict(day=day, market=dict(up=stat.up, down=stat.down, limit_up=stat.limit_up, limit_down=stat.limit_down,
                turnover=stat.total_turnover) if stat else None, account=account.get('pnl'), change=account.get('change'),
                contributions=diff, triggers=[r.title for r in sorted(alerts, key=lambda r:-r.level)],
                industry=[dict(name=r.sector_name, move=r.change_pct) for r in industry],
                disclosures=disclosures(session, day, end, codes),
                prior=previous_ranking(session, previous, day),
                trades=[dict(code=t['code'], side=t['direction'], name=t['name'], flags=buys.get(t['id'],{}).get('flags',[]),
                             gaps=buys.get(t['id'],{}).get('gaps',[])) for t in trades],
                follow=follow, invalid=held['invalid_codes'], short=names(ranking) if short else None,
                value=names([r for r in repair.get('items', []) if r.get('first_signal') == str(day)
                             or r.get('confirmed_on') == str(day)]) if repair.get('ready') else None,
                recovered=bool(value_data.get('recovered')))


def fundamentals(session, code, today=None):
    today = today or utc_now().astimezone(SH).date()
    def records(table):
        return session.exec(select(table).where(table.stock_code == code, table.end_date <= today,
            table.f_ann_date <= today, table.f_ann_date >= table.end_date)
            .order_by(table.end_date.desc()).limit(12)).all()
    earnings, flows, balance = records(FinIncome), records(FinCashflow), records(FinBalance)
    events = sorted({(r.f_ann_date, r.end_date) for r in earnings + flows + balance}, reverse=True)
    result = dict(events=[dict(day=d, period=p) for d,p in events[:5]], period=None,
                  positive=[], negative=[], missing=[])
    if not earnings:
        result['missing'].append('缺少附公告日期的利润表')
        return result
    income = earnings[0]
    day = income.end_date
    result['period'] = day
    previous = next((r for r in earnings if (r.end_date.year, r.end_date.month, r.end_date.day)
                     == (day.year - 1, day.month, day.day)), None)
    cash = next((r.n_cashflow_act for r in flows if r.end_date == day), None)
    sheet = next((r for r in balance if r.end_date == day), None)
    profit = income.n_income_attr_p
    def flag(ok, good, bad):
        result['positive' if ok else 'negative'].append(good if ok else bad)
    if profit is None:
        result['missing'].append('归母净利润缺失')
    elif profit < 0:
        result['negative'].append('累计归母净利润为负')
    if profit is not None and previous and previous.n_income_attr_p is not None:
        if profit != previous.n_income_attr_p:
            flag(profit > previous.n_income_attr_p, '归母净利润同比增加', '归母净利润同比下降')
    else:
        result['missing'].append('利润同比缺少可比数据')
    if cash is not None:
        if cash != 0:
            flag(cash > 0, '经营现金流为正', '经营现金流为负')
    else:
        result['missing'].append('同季现金流缺失')
    if sheet and sheet.total_cur_assets is not None and sheet.total_cur_liab is not None:
        if sheet.total_cur_liab > sheet.total_cur_assets:
            result['negative'].append('流动负债超过流动资产')
    else:
        result['missing'].append('流动资产或负债缺失')
    return result

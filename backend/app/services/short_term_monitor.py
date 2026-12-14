"""后台分钟采样与收盘扫描。无实时日线权限时只监测自选/关注池。"""
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation

import pandas as pd
from sqlalchemy import delete, func
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import Session, select

from ..config import settings
from ..database import engine
from ..models import MarketDailyStat, ShortTermMinute, ShortTermPeriod, ShortTermSamplingRound, Stock
from .etf_service import EtfService
from .job_monitor import record_progress, tracked_job
from .runtime_state import RuntimeStore, redact, utc_now
from .short_term import (SH, attach_holding_scope, close_signals, iso, minute_phase, minute_signals,
                         monitoring_scope, period_signal, persist, preferences)
from .tushare_client import TushareClient
from .minute_budget import MinuteBudget, MinuteBudgetError
from .short_term_coverage import blocked_round, save_round
from .short_term_schedule import HALF_HOUR_ENDS


def normalize_minutes(frame, requested, now, expected_period=None):
    if not isinstance(frame,pd.DataFrame) or frame.empty:
        return []
    fields = {'ts_code','time','close','amount'} | ({'open'} if expected_period is not None else set())
    if not fields.issubset(frame.columns):
        raise ValueError('分钟行情字段不完整')
    current=now.astimezone(SH)
    result={}
    for row in frame.to_dict('records'):
        code=str(row['ts_code'])
        frequency = '30MIN' if expected_period is not None else '1MIN'
        if code not in requested or ('freq' in row and str(row['freq']).upper()!=frequency):
            raise ValueError('分钟行情证券或周期不匹配')
        stamp=datetime.fromisoformat(str(row['time']))
        stamp=stamp.replace(tzinfo=SH) if stamp.tzinfo is None else stamp.astimezone(SH)
        if stamp.date()!=current.date() or stamp.second or stamp.microsecond or stamp>current.replace(second=0,microsecond=0):
            raise ValueError('分钟行情日期错误或尚未闭合')
        if not (time(9,31)<=stamp.time().replace(tzinfo=None)<=time(11,30) or time(13,1)<=stamp.time().replace(tzinfo=None)<=time(15)):
            raise ValueError('分钟行情不在连续交易时段')
        utc=stamp.astimezone(timezone.utc).replace(tzinfo=None)
        if expected_period is not None:
            if stamp.time() not in (*HALF_HOUR_ENDS[0], *HALF_HOUR_ENDS[1]):
                raise ValueError('30 分钟行情未对应完整交易时段')
            if utc != expected_period:
                continue
        try:
            close,amount=Decimal(str(row['close'])),Decimal(str(row['amount']))
            if not close.is_finite() or close<=0 or not amount.is_finite() or amount<0:
                raise ValueError('分钟价格或成交额无效')
            if expected_period is not None:
                opening = Decimal(str(row['open']))
                if not opening.is_finite() or opening <= 0:
                    raise ValueError('30 分钟开盘价无效')
        except InvalidOperation:
            raise ValueError('分钟数值无效') from None
        key=(code.split('.')[0],utc)
        value={'stock_code':key[0],'bar_time':utc,'close':str(close),'amount':str(amount)}
        if expected_period is not None:
            value['opening'] = str(opening)
        if key in result and result[key]!=value:
            raise ValueError('分钟行情重复且冲突')
        result[key]=value
    return list(result.values())


def scan_intraday(session, client=None, etf=None, store=None, now=None):
    store,etf,now=store or RuntimeStore(),etf or EtfService(),now or utc_now()
    phase,_=minute_phase(etf,now)
    config=preferences(store)
    if config.enabled and phase=='unknown':
        try:
            day=now.astimezone(SH).date()
            etf._fetch_trade_dates(day,day)  # 缺少年度缓存时只取官方日历，不推测工作日。
            phase,_=minute_phase(etf,now)
        except (RuntimeError,ValueError,TypeError) as error:
            report={'status':'unknown','phase':'unknown','date':str(now.astimezone(SH).date()),
                'checked_at':now.isoformat(),'written':0,'source_errors':1,'errors':[redact(str(error))],
                'message':'官方交易日历暂不可用，未启动分钟取数或判定正常。'}
            store.write('short-term-intraday',report);return report
        if phase=='unknown':
            return {'status':'unknown','phase':phase,'written':0,'message':'官方交易日历仍待确认，未启动分钟取数。'}
    if not config.enabled or phase not in ('trading','closing'):
        return {'status':'skipped','phase':phase,'message':'监控已关闭或当前不在连续交易时段。','written':0}
    day=now.astimezone(SH).date()
    scope=monitoring_scope(session,day,config,now)
    codes,refs,names=scope['codes'],scope['refs'],scope['names']
    selected=codes[:config.max_stocks]
    identities={row.code:row.exchange for row in session.exec(select(Stock).where(Stock.code.in_(selected))).all()}
    batches=[]
    for offset in range(0,len(selected),50):
        requested={code+'.'+identities[code] for code in selected[offset:offset+50] if code in identities}
        if requested:batches.append(requested)
    base={'date':str(day),'phase':phase,'checked_at':now.isoformat(),'pool':len(codes),'monitored':len(selected),
          'fresh':0,'move_ready':0,'amount_ready':0,'period_ready':0,'latest_bar_time':None,'limited':len(codes)-len(selected),
          'written':0,'source_errors':0,'errors':[]}
    if not batches:
        report={**base,'status':'skipped' if not selected else 'unknown',
                'message':'当前没有待监测股票。' if not selected else '监测股票缺少本地证券身份，未调用分钟接口。'}
        store.write('short-term-intraday',report);return report
    budget=MinuteBudget(store,now,etf.cached_trade_dates)
    try:decision=budget.reserve(len(batches),scheduled=True)
    except MinuteBudgetError as error:
        report={**base,'status':'unknown','message':str(error),'errors':[str(error)]}
        store.write('short-term-intraday',report);return report
    if not decision['allowed']:
        blocked_round(session, now, decision, len(selected))
        scheduled_wait = decision['blocked'] in ('window','spacing','calendar')
        report={**base,'status':'waiting' if scheduled_wait else 'limited','quota':decision,
                'period_minutes':decision['period_minutes'],'message':'本轮未调用上游。'+decision['message']}
        store.write('short-term-intraday',report);return report
    client=client or TushareClient(settings.tushare_token)
    period = decision['period_minutes']
    expected = datetime.fromisoformat(decision['period_end']).replace(tzinfo=None) if period == 30 else None
    table = ShortTermPeriod if period == 30 else ShortTermMinute
    fresh_rows={};errors=[];source_errors=0;written=0;quota_limited=False
    for requested in batches:
        try:
            frame=client.query('rt_min',ts_code=','.join(sorted(requested)),freq=f'{period}MIN')
            rows=normalize_minutes(frame,requested,now,expected)
            fresh=[row for row in rows if timedelta(0)<=now.astimezone(timezone.utc).replace(tzinfo=None)-row['bar_time']<=timedelta(seconds=120)]
            if fresh:
                statement=insert(table).values(fresh)
                fields = ('close','amount','opening') if period == 30 else ('close','amount')
                session.exec(statement.on_conflict_do_update(index_elements=['stock_code','bar_time'],
                    set_={key:getattr(statement.excluded,key) for key in fields}))
                session.commit()
            for row in fresh:
                code = row['stock_code']
                if code not in fresh_rows or row['bar_time'] > fresh_rows[code]['bar_time']:
                    fresh_rows[code] = row
            if len({row['stock_code'] for row in fresh})<len(requested):
                errors.append('部分股票未取得当期闭合行情。')
        except (RuntimeError,ValueError,TypeError) as error:
            session.rollback();errors.append(redact(str(error)))
            quota_limited=budget.failure(error)
            source_errors+=int(not quota_limited)
            break  # 权限、限流或故障时不继续压测接口。
    latest = max((row['bar_time'] for row in fresh_rows.values()), default=None)
    if latest is not None:
        budget.success(latest,len(fresh_rows),period,complete=not errors)
    policy=budget.policy(len(batches),scheduled=True)
    evaluations=[];move_ready=0;amount_ready=0;period_ready=0
    start=datetime.combine(day,time.min)-timedelta(hours=8)
    if period == 30:
        for code, row in sorted(fresh_rows.items()):
            item = period_signal(row,names.get(code,code),config,refs.get(code))
            if item is not None:
                evaluations.append(item)
                period_ready += 1
    elif policy['continuous_rules_available'] and fresh_rows:
        rows=session.exec(select(ShortTermMinute).where(ShortTermMinute.stock_code.in_(fresh_rows),ShortTermMinute.bar_time>=start,
            ShortTermMinute.bar_time<=now.astimezone(timezone.utc).replace(tzinfo=None))).all()
        grouped={}
        for row in rows:grouped.setdefault(row.stock_code,[]).append(row)
        for code in sorted(fresh_rows):
            items,coverage=minute_signals(code,names.get(code,code),grouped.get(code,[]),now,config,refs.get(code))
            evaluations.extend(items);move_ready+=int(coverage['move_ready']);amount_ready+=int(coverage['amount_ready'])
    held = set(scope['holdings']).intersection(fresh_rows)
    if held:
        from .holding_risk import samples, intraday_risks
        series = samples(session, held, day, now, period)
        # A missing or suspended sample cannot trigger or clear a risk.
        fresh = {code: rows for code, rows in series.items() if rows[-1].bar_time == fresh_rows[code]['bar_time']}
        evaluations.extend(intraday_risks(session, scope, day, etf.cached_trade_dates(day-timedelta(days=40), day), fresh))
    if evaluations:
        attach_holding_scope(evaluations,scope)
        written=persist(session,evaluations,now)
    for model in (ShortTermMinute, ShortTermPeriod):
        session.exec(delete(model).where(model.bar_time<start-timedelta(days=14)))
    state='limited' if quota_limited else 'ready' if not errors and len(fresh_rows)==len(selected) else 'partial'
    outcome = ('provider_quota' if policy['provider_daily_exhausted'] else 'source_limit') if quota_limited else (
        'source_error' if source_errors else 'complete' if state == 'ready' else 'partial' if fresh_rows else 'empty')
    window = expected or now.astimezone(timezone.utc).replace(tzinfo=None, second=0, microsecond=0)
    save_round(session, window, period, now, outcome, len(selected), len(fresh_rows))
    session.exec(delete(ShortTermSamplingRound).where(ShortTermSamplingRound.window_at < start - timedelta(days=14)))
    session.commit()
    message=(errors[0] if errors else '本轮已取得闭合行情。')+' '+policy['message']
    report={'status':state, 'date':str(day),'phase':phase,
        'checked_at':now.isoformat(),'latest_bar_time':iso(latest),'pool':len(codes),'monitored':len(selected),
        'fresh':len(fresh_rows),'move_ready':move_ready,'amount_ready':amount_ready,'period_ready':period_ready,
        'period_minutes':period,'limited':len(codes)-len(selected),
        'errors':errors[:3],'source_errors':source_errors,'written':written,'quota':policy,'message':message}
    store.write('short-term-intraday',report)
    return report


def scan_close(session, day=None, store=None, now=None, notify=True):
    store,now=store or RuntimeStore(),now or utc_now()
    local=now.astimezone(SH)
    # 收盘扫描不使用盘中当天未闭合的资料。
    cutoff=local.date() if local.hour>=15 else local.date()-timedelta(days=1)
    latest=session.exec(select(func.max(MarketDailyStat.stat_date)).where(MarketDailyStat.stat_date<=cutoff)).one()
    target=day or latest
    if target is None or target>cutoff:return {'status':'unknown','written':0,'message':'尚无所需收盘资料。'}
    evaluations,coverage=close_signals(session,target,preferences(store),now=now)
    written=persist(session,evaluations,now,notify=notify and target==latest) if evaluations else 0
    report={**coverage,'checked_at':now.isoformat(),'written':written}
    store.write('short-term-close-'+target.strftime('%Y%m%d'),report)
    return report


@tracked_job('short-term')
def run(mode='auto', history_days=1):
    config=preferences()
    if not config.enabled:
        record_progress(skipped=1,confirmed_skip=True,message='短线异动监控已关闭');return
    with Session(engine) as session:
        if mode in ('auto','intraday'):
            report=scan_intraday(session)
            record_progress(succeeded=int(report.get('status')=='ready'),failed=report.get('source_errors',0),
                deferred=int(report.get('status') in ('partial','unknown') and not report.get('source_errors')),
                skipped=int(report.get('status') in ('skipped','limited','waiting')),confirmed_skip=report.get('status') in ('skipped','limited','waiting'),
                written_rows=report.get('written',0),message=report.get('message','分钟扫描已结束'))
        if mode in ('auto','close'):
            now=utc_now().astimezone(SH);cutoff=now.date() if now.hour>=15 else now.date()-timedelta(days=1)
            days=session.exec(select(MarketDailyStat.stat_date).where(MarketDailyStat.stat_date<=cutoff)
                .order_by(MarketDailyStat.stat_date.desc()).limit(history_days)).all()
            for day in sorted(days):
                report=scan_close(session,day,notify=day==days[0])
                record_progress(succeeded=int(report.get('status')=='ready'),deferred=int(report.get('status')!='ready'),
                    written_rows=report.get('written',0),message=report.get('message','收盘扫描已结束'))

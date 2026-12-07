"""触发/判断后的收盘价格回看，使用真实日历与对应日因子，不推定交易收益。"""
from bisect import bisect_right
from collections import Counter
from datetime import timedelta
from decimal import Decimal
from statistics import median
from sqlalchemy import and_,func,or_
from sqlmodel import select
from ..models import (ShortTermEvent,ReviewObservation,Stock,
    StockDailyQuote,StockAdjustmentFactor)
from .etf_service import EtfService
from .holding_scope import SH,utc,cutoff_for
from .runtime_state import utc_now
from .price_basis import price_change,positive_decimal
from .review_records import chunks
from .verification_history import known_verifications
from .signal_feedback import latest_cycles

HORIZONS=(1,3,5)
LABELS={'daily_move':'收盘价格异动','after_limit_weak':'涨停后走弱','daily_amount':'收盘成交放大',
    'move_5m':'分钟价格异动','minute_amount':'分钟成交放大','seat_flow_day':'席位单日披露','seat_flow_multi':'席位累计披露'}


def number(value):
    return float(round(value,4)) if value is not None else None


def prices(session,required,model,value):
    output={};codes=list(required)
    # 每条查询至多10只股票、每只至多90个日期；只取必要列和日期。
    for batch in chunks(codes,10):
        filters=[and_(model.stock_code==code,model.trade_date.in_(required[code])) for code in batch]
        for code,day,amount in session.exec(select(model.stock_code,model.trade_date,value).where(or_(*filters))).all():
            output[(code,day)]=amount
    return output


class OutcomeReview:
    def __init__(self,now=None,calendar=None):
        self.now=utc(now or utc_now());self.calendar=calendar or EtfService().cached_trade_dates

    def samples(self,session,start,day,source):
        if source=='observations':
            records=session.exec(select(ReviewObservation).where(ReviewObservation.observation_date>=start,
                ReviewObservation.observation_date<=day).order_by(ReviewObservation.observation_date,ReviewObservation.id)).all()
            verified=known_verifications(session,[row.id for row in records],day,cutoff_for(day,self.now))
            result=[]
            for row in records:
                verification=verified.get(row.id)
                result.append({'id':row.id,'code':row.stock_code,'date':row.observation_date,'kind':'observation',
                    'title':row.reason,'criterion':row.criterion,'deadline':str(row.deadline),'recorded':row.created_at,
                    'verdict':verification.verdict if verification else '待验证',
                    'explanation':verification.explanation if verification else '',
                    'verified_on':str(verification.review_date) if verification else None,
                    'verified_at':utc(verification.updated_at).isoformat() if verification else None,
                    'feedback':None,'link':{'path':'/review','query':{'date':str(day),'observation':str(row.id)}}})
            return result,0
        ids=select(func.min(ShortTermEvent.id)).where(ShortTermEvent.business_date>=start, ShortTermEvent.mode.in_(('close', 'intraday')),
            ShortTermEvent.business_date<=day,ShortTermEvent.active.is_(True),ShortTermEvent.notify.is_(True),
            ShortTermEvent.detected_at<=self.now.replace(tzinfo=None)).group_by(ShortTermEvent.event_key,ShortTermEvent.cycle)
        records=session.exec(select(ShortTermEvent.id,ShortTermEvent.event_key,ShortTermEvent.cycle,ShortTermEvent.subject,
            ShortTermEvent.business_date,ShortTermEvent.kind,ShortTermEvent.title,ShortTermEvent.mode,
            ShortTermEvent.category,ShortTermEvent.detected_at).where(ShortTermEvent.id.in_(ids))).all()
        eligible=[row for row in records if row.category=='stock' and len(row.subject)==6 and row.subject.isdigit()]
        feedback=latest_cycles(session,[row.event_key for row in eligible],day)
        return [{'id':row.id,'code':row.subject,'date':row.business_date,'kind':row.kind,'title':row.title,
            'recorded':row.detected_at,'feedback':feedback.get((row.event_key,row.cycle)),
            'link':{'path':'/','query':{'tab':'short-term','mode':row.mode,'date':str(row.business_date),'event':str(row.id)}}}
            for row in eligible],len(records)-len(eligible)

    def get(self,session,day=None,days=30,source='events',kind='',page=1,page_size=20):
        local=self.now.astimezone(SH);day=day or local.date()
        if day>local.date():raise ValueError('不能回看未来日期')
        start=day-timedelta(days=days-1)
        rows,excluded=self.samples(session,start,day,source)
        kinds=Counter(row['kind'] for row in rows)
        if kind:rows=[row for row in rows if row['kind']==kind]
        calendar=self.calendar(start,day)
        dates=sorted(set(calendar[0])) if calendar else []
        closed=day if day<local.date() or local.hour>=15 else day-timedelta(days=1)
        required={}
        for row in rows:
            recorded=utc(row['recorded'])
            row['recorded_at']=recorded.isoformat()
            row['late']=recorded.astimezone(SH).date()>row['date'] or recorded>self.now
            row['outcomes']={}
            following=dates[bisect_right(dates,row['date']):]
            for horizon in HORIZONS:
                target=following[horizon-1] if len(following)>=horizon else None
                state='unknown' if not calendar or row['date'] not in dates else 'pending' if row['date']>closed or target is None or target>closed else 'matured'
                reason='官方交易日历未确认' if not calendar else '基准日不是已确认交易日' if row['date'] not in dates else '尚未经过足够的已收盘交易日'
                row['outcomes'][str(horizon)]={'status':state,'target_date':str(target) if target else None,
                    'change_pct':None,'message':reason if state!='matured' else '', 'missing':[]}
                if state=='matured':required.setdefault(row['code'],set()).update((row['date'],target))
        quotes=prices(session,required,StockDailyQuote,StockDailyQuote.close) if required else {}
        factors=prices(session,required,StockAdjustmentFactor,StockAdjustmentFactor.factor) if required else {}
        names={}
        for batch in chunks(list({row['code'] for row in rows})):
            names.update(dict(session.exec(select(Stock.code,Stock.name).where(Stock.code.in_(batch))).all()))
        for row in rows:
            row['name']=names.get(row['code'],row['code'])
            for result in row['outcomes'].values():
                if result['status']!='matured':continue
                from datetime import date
                target=date.fromisoformat(result['target_date'])
                base_key=(row['code'],row['date']);target_key=(row['code'],target)
                missing=[]
                for key,label in ((base_key,'基准日'),(target_key,'目标日')):
                    if positive_decimal(quotes.get(key)) is None:missing.append(label+'收盘价')
                    if positive_decimal(factors.get(key)) is None:missing.append(label+'复权因子')
                if missing:result.update(status='missing',missing=missing,message='缺少'+ '、'.join(missing));continue
                change=price_change(quotes[base_key],quotes[target_key],factors[base_key],factors[target_key])
                result.update(status='valid',change_pct=number(change),base_close=str(quotes[base_key]),
                    target_close=str(quotes[target_key]),base_factor=str(factors[base_key]),target_factor=str(factors[target_key]))
            row['date']=str(row['date']);del row['recorded']
        included=[row for row in rows if not row['late']]
        statistics={}
        for horizon in HORIZONS:
            results=[row['outcomes'][str(horizon)] for row in included]
            counts=Counter(row['status'] for row in results)
            values=[Decimal(str(row['change_pct'])) for row in results if row['status']=='valid']
            statistics[str(horizon)]={'valid':counts['valid'],'missing':counts['missing'],'pending':counts['pending'],
                'unknown':counts['unknown'],'matured':counts['valid']+counts['missing'],
                'mean_pct':number(sum(values)/len(values)) if values else None,
                'median_pct':number(median(values)) if values else None,
                'up':sum(value>0 for value in values),'flat':sum(value==0 for value in values),'down':sum(value<0 for value in values)}
        feedback_counts=Counter(row['feedback']['rating'] for row in rows if row.get('feedback') and row['feedback']['rating']!='clear')
        verdicts=Counter(row.get('verdict') for row in rows) if source=='observations' else Counter()
        rows.sort(key=lambda row:(row['date'],row['id']),reverse=True)
        total=len(rows);pages=max(1,(total+page_size-1)//page_size);page=min(page,pages)
        return {'date':str(day),'window_start':str(start),'source':source,'days':days,'calendar_known':bool(calendar),
            'closed_through':str(closed),'items':rows[(page-1)*page_size:page*page_size],'page':page,'pages':pages,'total':total,
            'kinds':[{'kind':key,'label':LABELS.get(key,'其他股票触发'),'count':count} for key,count in sorted(kinds.items())],
            'summary':{'samples':total,'included':len(included),'late':total-len(included),'excluded_non_stock':excluded,
                'horizons':statistics,'feedback':{key:feedback_counts[key] for key in ('useful','noise','incorrect')},
                'verdicts':dict(verdicts)},
            'method':'以所属日收盘为基准，按官方交易日历比较后续1/3/5日收盘及对应复权因子；盘中触发也从当日收盘起算。',
            'note':'汇总排除跨日补录或时间异常样本；缺失与未到期分别列出。价格变化不是交易收益，也不代表判断正确或模型准确率。',
            'scope_note':'股票触发每个日期、规则和轮次只取首次有效触发，升级不新增样本；市场、板块和ETF篮子不套用个股价格。回看采用现有缓存，事后订正可能影响结果。'}

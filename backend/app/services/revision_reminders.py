"""只把持仓或待验证关注相关的实质修订并入提醒，已读绑定可见版本上限。"""
import hashlib
from datetime import datetime,time,timedelta,date
from decimal import Decimal,InvalidOperation
from sqlalchemy import func
from sqlmodel import select
from ..models import DataRevision,RevisionReminderState,ReviewObservation,ReviewVerification,Stock
from .data_revisions import changes,SOURCES
from .holding_scope import positions,utc,SH
from .runtime_state import utc_now
from .review_records import latest_records,chunks,PENDING

SUPPORTED=('stock_quotes','stock_factors','etf_quotes','financial_income','financial_balance','financial_cashflow')
METADATA={'ts_code','end_date','ann_date','f_ann_date','cached_f_ann_date','comp_type','end_type','update_flag'}

def cutoff_for(day,now):
    return min(utc(now),datetime.combine(day+timedelta(days=1),time.min,tzinfo=SH).astimezone(utc(now).tzinfo)).replace(tzinfo=None)

def known_observations(session,day,cutoff):
    rows=session.exec(select(ReviewObservation).where(ReviewObservation.observation_date<=day,ReviewObservation.created_at<cutoff)).all()
    verified=latest_records(session,ReviewVerification,[row.id for row in rows],ReviewVerification.review_date,day,recorded_before=cutoff)
    return rows,verified

def material(row):
    result=[]
    for change in changes(row):
        field=change['field']
        if field in METADATA:continue
        if row.source=='stock_quotes' and field not in ('close','change_pct','amount'):continue
        try:
            before,after=Decimal(str(change['before'])),Decimal(str(change['after']))
            if before.is_finite() and after.is_finite() and before==after:continue
        except (InvalidOperation,ValueError):pass
        result.append(change)
    return result

def group_key(row):return hashlib.sha256(f'{row.source}|{row.subject}|{row.business_date}'.encode()).hexdigest()

def collect(session,day,days=30,now=None,holdings=None):
    now=utc(now or utc_now());cutoff=cutoff_for(day,now)
    holdings=holdings or positions(session,day,now)
    observations,verified=known_observations(session,day,cutoff)
    pending=[r for r in observations if r.id not in verified or verified[r.id].verdict in PENDING]
    refs={}
    for row in pending:refs.setdefault(row.stock_code,[]).append(row)
    codes=set(refs)|set(holdings['positions'])
    rows=[];start=datetime.combine(day-timedelta(days=days-1),time.min)-timedelta(hours=8)
    for batch in chunks(sorted(codes)):
        rows.extend(session.exec(select(DataRevision).where(DataRevision.subject.in_(batch),DataRevision.source.in_(SUPPORTED),
            DataRevision.captured_at>=start,DataRevision.captured_at<cutoff,DataRevision.business_date<=day).order_by(DataRevision.id)).all())
    grouped={}
    for row in rows:
        delta=material(row)
        if not delta:continue
        if row.source.startswith('financial_') and row.business_date<date(day.year-2,1,1):continue
        matched=[r for r in refs.get(row.subject,[]) if row.source.startswith('financial_') or r.observation_date<=row.business_date<=r.deadline]
        holding=holdings['positions'].get(row.subject)
        if not holding and not matched:continue
        key=group_key(row)
        grouped.setdefault(key,[]).append((row,delta,matched,holding))
    states={}
    for batch in chunks(list(grouped)):
        ranked=select(RevisionReminderState.id.label('rid'),func.row_number().over(partition_by=RevisionReminderState.group_key,
            order_by=(RevisionReminderState.effective_date.desc(),RevisionReminderState.id.desc())).label('n')).where(
            RevisionReminderState.group_key.in_(batch),RevisionReminderState.effective_date<=day,RevisionReminderState.created_at<cutoff).subquery()
        states.update({r.group_key:r for r in session.exec(select(RevisionReminderState).join(ranked,RevisionReminderState.id==ranked.c.rid).where(ranked.c.n==1)).all()})
    names={}
    for batch in chunks(sorted(codes)):names.update(dict(session.exec(select(Stock.code,Stock.name).where(Stock.code.in_(batch))).all()))
    items=[]
    for key,history in grouped.items():
        row,delta,matched,holding=history[-1];state=states.get(key)
        handled=state and state.action!='reset' and state.upto_revision_id>=row.id
        revision={'group_key':key,'latest_revision_id':row.id,'records':len(history),'source':row.source,'source_label':SOURCES[row.source],
            'business_date':str(row.business_date),'changes':delta[:3],'changed_fields':len(delta),
            'first_captured_at':utc(history[0][0].captured_at).isoformat(),
            'observations':[{'id':r.id,'date':str(r.observation_date),'reason':r.reason} for r in matched[:20]],'more_observations':len(matched)>20}
        captured=utc(row.captured_at)
        link={'path':'/system','query':{'tab':'revisions','subject':row.subject,'source':row.source,'revision':str(row.id),'as_of':str(day)}}
        items.append({'key':'revision:'+key,'source':'revision','title':f'{names.get(row.subject,row.subject)} 的相关源数据有修订',
            'message':f'{SOURCES[row.source]} · 数据所属 {row.business_date}，本窗口合并 {len(history)} 次实质修订。建议重查依据，原判断未修改。',
            'priority':1,'date':str(captured.astimezone(SH).date()),'code':row.subject,'name':names.get(row.subject,row.subject),
            'unread':not bool(handled),'state':('ignored' if state.action=='ignore' else 'read') if handled else 'unread','holding':holding,
            'recorded_at':captured.isoformat(),'link':link,'evidence_link':link,'event':None,'review':None,'feedback':None,'revision':revision})
    return items

def mark(session,revision_id,day,action,now=None):
    now=utc(now or utc_now())
    if day!=now.astimezone(SH).date():raise ValueError('历史修订提醒仅供查看，请切回今天处理')
    row=session.get(DataRevision,revision_id)
    if row is None:raise ValueError('修订记录不存在')
    candidates=collect(session,day,90,now)
    current=next((item for item in candidates if item['revision']['group_key']==group_key(row)),None)
    if current is None or row.id>current['revision']['latest_revision_id'] or not material(row):raise ValueError('该版本不在当前关联提醒范围内')
    key=group_key(row)
    previous=session.exec(select(RevisionReminderState).where(RevisionReminderState.group_key==key).order_by(RevisionReminderState.id.desc()).limit(1)).first()
    if previous and previous.upto_revision_id==row.id and previous.action==action:return {'saved':True}
    session.add(RevisionReminderState(group_key=key,upto_revision_id=row.id,action=action,effective_date=day,created_at=now.replace(tzinfo=None)))
    session.commit()
    return {'saved':True}

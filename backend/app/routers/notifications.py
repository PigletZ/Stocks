from datetime import date
from typing import Literal, Optional
from pydantic import BaseModel,ConfigDict
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlmodel import Session
from ..database import get_session
from ..services.notifications import NotificationService
from ..services.outcome_review import OutcomeReview
from ..services import signal_feedback
from ..services.runtime_state import utc_now
from ..services.short_term import SH
from ..models import ShortTermEvent,SignalFeedback
from sqlmodel import select


def checked_event(session,event_id,day):
    event=session.get(ShortTermEvent,event_id)
    if event is None:raise HTTPException(404,'触发记录不存在')
    if day<event.business_date or day>utc_now().astimezone(SH).date():raise HTTPException(400,'反馈日期须在触发日期与今天之间')
    return event

router = APIRouter()


class Device(BaseModel):
    model_config = ConfigDict(extra='forbid')
    endpoint: str
    action: Literal['enable', 'disable', 'status']


@router.get('/push-key')
def push_key():
    from ..services.risk_push import signing_key, public_key
    try:
        return {'key': public_key(signing_key())}
    except (OSError, ValueError, ImportError):
        raise HTTPException(503, '尚未配置设备推送')


@router.post('/push-device')
def change_device(body: Device, session: Session = Depends(get_session)):
    from ..services.risk_push import registration
    return registration(session, body.endpoint, body.action)


@router.get('/summary')
def summary(session:Session=Depends(get_session)):
    result=NotificationService().get(session,page_size=1,focus='recent')
    return {key:result[key] for key in ('date','window_start','counts','focus')}

@router.get('/weekly')
def weekly(week:Optional[date]=None,session:Session=Depends(get_session)):
    from ..services.weekly_review import WeeklyReview
    try:return WeeklyReview().get(session,week)
    except ValueError as error:raise HTTPException(400,str(error)) from None

@router.get('/weekly/export')
def weekly_export(week:Optional[date]=None,format:Literal['markdown','csv']='markdown',session:Session=Depends(get_session)):
    from ..services.weekly_review import WeeklyReview,markdown,csv_export
    try:report=WeeklyReview().get(session,week)
    except ValueError as error:raise HTTPException(400,str(error)) from None
    content=markdown(report) if format=='markdown' else csv_export(report)
    extension='md' if format=='markdown' else 'csv'
    return Response(content,media_type='text/markdown' if format=='markdown' else 'text/csv',headers={
        'Content-Disposition':f'attachment; filename="stocks-weekly-{report["week_start"]}.{extension}"','Cache-Control':'no-store'})


class WeeklyFinalIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    week:date
    expected_version:int=0


@router.get('/weekly/finals')
def weekly_finals(week:date,session:Session=Depends(get_session)):
    from ..services.weekly_finals import listing
    return {'items':listing(session,week)}


@router.post('/weekly/finals')
def save_weekly_final(body:WeeklyFinalIn,session:Session=Depends(get_session)):
    from ..services.weekly_finals import save,FinalConflict
    try:return save(session,body.week,body.expected_version)
    except FinalConflict as error:raise HTTPException(409,str(error)) from None
    except ValueError as error:raise HTTPException(400,str(error)) from None


@router.get('/weekly/finals/{final_id}')
def weekly_final(final_id:int,session:Session=Depends(get_session)):
    import json
    from ..services.weekly_finals import read,info
    try:row=read(session,final_id)
    except LookupError as error:raise HTTPException(404,str(error)) from None
    except ValueError as error:raise HTTPException(409,str(error)) from None
    return {'report':json.loads(row.report_json),'final':info(row)}


@router.get('/weekly/archive')
def weekly_archive(page:int=Query(1,ge=1),session:Session=Depends(get_session)):
    from ..services.weekly_finals import archive
    return archive(session,page)


@router.get('/weekly/finals/{final_id}/export')
def export_weekly_final(final_id:int,format:Literal['markdown','csv']='markdown',session:Session=Depends(get_session)):
    from ..services.weekly_finals import read
    try:row=read(session,final_id)
    except LookupError as error:raise HTTPException(404,str(error)) from None
    except ValueError as error:raise HTTPException(409,str(error)) from None
    content=row.markdown_text if format=='markdown' else row.csv_text
    extension='md' if format=='markdown' else 'csv'
    return Response(content,media_type='text/markdown' if format=='markdown' else 'text/csv',headers={
        'Content-Disposition':f'attachment; filename="stocks-weekly-{row.week_start}-v{row.version}.{extension}"','Cache-Control':'no-store'})


@router.get('')
def notifications(target:Optional[date]=Query(None,alias='date'),days:int=Query(30,ge=1,le=90),
                  source:Literal['all','review','short_term','monitor','seat','etf','revision','value','strategy']='all',
                  state:Literal['unread','processed','all']='unread',holdings_only:bool=False,
                  page:int=Query(1,ge=1),page_size:int=Query(20,ge=1,le=50),grouped:bool=False,
                  focus:Literal['all','recent']='all',session:Session=Depends(get_session)):
    try:return NotificationService().get(session,target,days,source,state,holdings_only,page,page_size,grouped,focus)
    except ValueError as error:raise HTTPException(400,str(error)) from None

class RevisionStateInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    date:date
    action:Literal['read','ignore','reset']

@router.put('/revisions/{revision_id}/state')
def revision_state(revision_id:int,body:RevisionStateInput,session:Session=Depends(get_session)):
    from ..services.revision_reminders import mark
    try:return mark(session,revision_id,body.date,body.action)
    except ValueError as error:raise HTTPException(400,str(error)) from None


@router.get('/outcomes')
def outcomes(target:Optional[date]=Query(None,alias='date'),days:int=Query(30,ge=1,le=90),
             source:Literal['events','observations']='events',kind:str=Query('',max_length=80),
             page:int=Query(1,ge=1),page_size:int=Query(20,ge=1,le=50),session:Session=Depends(get_session)):
    try:return OutcomeReview().get(session,target,days,source,kind,page,page_size)
    except ValueError as error:raise HTTPException(400,str(error)) from None


@router.post('/events/{event_id}/feedback')
def feedback(event_id:int,body:signal_feedback.FeedbackInput,session:Session=Depends(get_session)):
    event=checked_event(session,event_id,body.date)
    return signal_feedback.save(session,event,body)


@router.get('/events/{event_id}/feedback')
def feedback_history(event_id:int,target:date=Query(...,alias='date'),page:int=Query(1,ge=1),session:Session=Depends(get_session)):
    checked_event(session,event_id,target)
    from sqlalchemy import func
    statement=select(SignalFeedback).where(SignalFeedback.event_id==event_id,SignalFeedback.effective_date<=target)
    total=session.exec(select(func.count()).select_from(statement.subquery())).one();pages=max(1,(total+9)//10);page=min(page,pages)
    rows=session.exec(statement.order_by(SignalFeedback.effective_date.desc(),SignalFeedback.id.desc()).offset((page-1)*10).limit(10)).all()
    return {'items':[signal_feedback.view(row) for row in rows],'page':page,'pages':pages,'total':total}

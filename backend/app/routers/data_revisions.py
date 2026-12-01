from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session
from ..database import get_session
from ..models import DataRevision
from ..services import data_revisions as revisions

router = APIRouter()

def checked_day(value=None):
    today = datetime.now(revisions.SH).date()
    if value and value > today:raise HTTPException(400,'不能查询未来日期的修订记录')
    return value or today

@router.get('')
def listing(as_of:Optional[date]=None, days:int=Query(30,ge=1,le=365), source:Optional[str]=None,
    subject:Optional[str]=Query(None,max_length=20), business_date:Optional[date]=None,
    page:int=Query(1,ge=1,le=100000), session:Session=Depends(get_session)):
    as_of=checked_day(as_of)
    if source and source not in revisions.SOURCES:raise HTTPException(400,'不支持的数据类型')
    if business_date and business_date>as_of:raise HTTPException(400,'数据所属日期不能晚于查看日期')
    return revisions.listing(session,as_of,days,source,subject,business_date,page)

@router.get('/{record_id}')
def detail(record_id:int,as_of:Optional[date]=None,session:Session=Depends(get_session)):
    as_of=checked_day(as_of);row=session.get(DataRevision,record_id)
    cutoff=datetime.combine(as_of+timedelta(days=1),time.min)-timedelta(hours=8)
    if row is None or row.business_date>as_of or row.captured_at>=cutoff:raise HTTPException(404,'修订记录不存在或不在查看日期范围内')
    return revisions.detail(session,row,as_of)

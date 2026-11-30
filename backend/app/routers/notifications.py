from datetime import date
from typing import Literal, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session
from ..database import get_session
from ..services.notifications import NotificationService

router = APIRouter()


@router.get('/summary')
def summary(session:Session=Depends(get_session)):
    result=NotificationService().get(session,page_size=1)
    return {key:result[key] for key in ('date','window_start','counts')}


@router.get('')
def notifications(target:Optional[date]=Query(None,alias='date'),days:int=Query(30,ge=1,le=90),
                  source:Literal['all','review','short_term','seat','etf']='all',
                  state:Literal['unread','processed','all']='unread',holdings_only:bool=False,
                  page:int=Query(1,ge=1),page_size:int=Query(20,ge=1,le=50),session:Session=Depends(get_session)):
    try:return NotificationService().get(session,target,days,source,state,holdings_only,page,page_size)
    except ValueError as error:raise HTTPException(400,str(error)) from None

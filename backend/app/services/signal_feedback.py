"""触发版本的人工反馈；追加保存，原触发和已读状态保持独立。"""
from datetime import date
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field,model_validator
from sqlalchemy import func
from sqlmodel import select
from ..models import SignalFeedback,ShortTermEvent
from .review_records import chunks


class FeedbackInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    date:date
    rating:Literal['useful','noise','incorrect','clear']
    comment:str=Field(default='',max_length=1000)

    @model_validator(mode='after')
    def reason(self):
        self.comment=self.comment.strip()
        if self.rating=='incorrect' and not self.comment:raise ValueError('请填写疑似误报的具体依据')
        return self


def view(row):
    if not row:return None
    return {'id':row.id,'event_id':row.event_id,'rating':row.rating,'comment':row.comment,
        'date':str(row.effective_date),'created_at':row.created_at.isoformat()+'+00:00'}


def latest(session,ids,as_of):
    result={}
    for batch in chunks(list(set(ids))):
        ranked=select(SignalFeedback.id.label('record_id'),func.row_number().over(partition_by=SignalFeedback.event_id,
            order_by=(SignalFeedback.effective_date.desc(),SignalFeedback.id.desc())).label('position'))\
            .where(SignalFeedback.event_id.in_(batch),SignalFeedback.effective_date<=as_of).subquery()
        rows=session.exec(select(SignalFeedback).join(ranked,SignalFeedback.id==ranked.c.record_id).where(ranked.c.position==1)).all()
        result.update({row.event_id:view(row) for row in rows})
    return result


def latest_cycles(session,keys,as_of):
    result={}
    for batch in chunks(list(set(keys))):
        ranked=select(SignalFeedback.id.label('record_id'),ShortTermEvent.event_key,ShortTermEvent.cycle,
            func.row_number().over(partition_by=(ShortTermEvent.event_key,ShortTermEvent.cycle),
                order_by=(SignalFeedback.effective_date.desc(),SignalFeedback.id.desc())).label('position'))\
            .join(ShortTermEvent,ShortTermEvent.id==SignalFeedback.event_id)\
            .where(ShortTermEvent.event_key.in_(batch),SignalFeedback.effective_date<=as_of).subquery()
        for row,key,cycle in session.exec(select(SignalFeedback,ranked.c.event_key,ranked.c.cycle)
            .join(ranked,SignalFeedback.id==ranked.c.record_id).where(ranked.c.position==1)).all():
            result[(key,cycle)]=view(row)
    return result


def save(session,event,body):
    old=latest(session,[event.id],body.date).get(event.id)
    if old and old['date']==str(body.date) and old['rating']==body.rating and old['comment']==body.comment:return old
    row=SignalFeedback(event_id=event.id,effective_date=body.date,rating=body.rating,comment=body.comment)
    session.add(row);session.commit();session.refresh(row)
    return view(row)

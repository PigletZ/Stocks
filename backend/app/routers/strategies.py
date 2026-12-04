from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlmodel import Session

from ..database import get_session
from ..services import strategy_calibration as calibration
from ..services.strategy_discovery import diagnose, discover
from ..services.strategy_value import read_value_snapshot


router = APIRouter()


@router.get('/value-watch')
def value_watch(
    target: Optional[date] = Query(None, alias='date'),
    page: int = Query(1, ge=1),
    mode: Literal['value', 'combined'] = 'value',
    session: Session = Depends(get_session),
):
    if mode == 'combined':
        raise HTTPException(410, '联合榜已下线，请改用价值观察或短线量价转强')
    return read_value_snapshot(session, target, page)


@router.get('/volume-price-strength')
def volume_price_strength(
    target: Optional[date] = Query(None, alias='date'),
    page: int = Query(1, ge=1),
    view: Literal['candidate', 'near', 'extended'] = 'candidate',
    session: Session = Depends(get_session),
):
    try:
        return discover(session, target, page, view=view)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


@router.get('/volume-price-strength/diagnose')
def diagnose_volume_price_strength(
    code: str = Query(..., pattern=r'^\d{6}$'),
    target: Optional[date] = Query(None, alias='date'),
    session: Session = Depends(get_session),
):
    try:
        result = diagnose(session, code, target)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None
    if result is None:
        raise HTTPException(404, '本地股票名单没有该代码')
    return result


class RestoreRequest(BaseModel):
    expected_id: int = Field(ge=1)


@router.get('/volume-price-strength/calibration')
def calibration_status(session: Session = Depends(get_session)):
    return calibration.dashboard(session)


@router.post('/volume-price-strength/calibration/run')
def run_calibration(session: Session = Depends(get_session)):
    if calibration.run_calibration(session) is None:
        raise HTTPException(409, '已经有校准任务正在执行，请稍后刷新')
    return calibration.dashboard(session)


@router.post('/volume-price-strength/calibration/rollback')
def restore_calibration(body: RestoreRequest, session: Session = Depends(get_session)):
    try:
        return calibration.rollback(session, body.expected_id)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None

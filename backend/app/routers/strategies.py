from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlmodel import Session

from ..database import get_session
from ..services import strategy_calibration as calibration
from ..services.review_ai import AuditBusy, AuditUnavailable
from ..services.strategy_discovery import diagnose, discover
from ..services.strategy_short_archive import archive_outcomes
from ..services.strategy_value import read_value_snapshot
from ..services.strategy_value_diagnosis import diagnose_value
from ..services.strategy_value_advice import advice_response, snapshot_for
from ..services.strategy_value_repair import repair_outcomes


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


@router.get('/value-watch/diagnose')
def value_diagnose(code: str = Query(..., pattern=r'^\d{6}$'),
                   target: Optional[date] = Query(None, alias='date'), session: Session = Depends(get_session)):
    result = diagnose_value(session, code, target)
    if result is None:
        raise HTTPException(404, '本地股票名单没有该代码')
    return result


@router.get('/value-watch/repair/outcomes')
def value_repair_outcomes(day: date = Query(..., alias='date'), session: Session = Depends(get_session)):
    if snapshot_for(session, day) is None:
        raise HTTPException(404, '该日没有价值快照')
    return repair_outcomes(session, day)


@router.get('/value-watch/advice')
@router.post('/value-watch/advice')
def value_advice(
    request: Request,
    day: date = Query(..., alias='date'),
    code: str = Query(..., pattern=r'^\d{6}$'),
    session: Session = Depends(get_session),
):
    try:
        advice = advice_response(session, day, code, generate=request.method == 'POST')
    except AuditBusy as error:
        raise HTTPException(409, str(error)) from None
    except AuditUnavailable as error:
        raise HTTPException(503, str(error)) from None
    if advice is None:
        raise HTTPException(404, '该股票在指定日期没有价值观察记录')
    return advice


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


@router.get('/volume-price-strength/archived-outcomes')
def short_archived_outcomes(
    target: Optional[date] = Query(None, alias='date'),
    session: Session = Depends(get_session),
):
    try:
        return archive_outcomes(session, target)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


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

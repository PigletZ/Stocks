from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session

from ..database import get_session
from ..services.strategy_discovery import diagnose, discover


router = APIRouter()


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

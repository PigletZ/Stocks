from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session

from ..database import get_session
from ..services.strategy_discovery import discover


router = APIRouter()


@router.get('/volume-price-strength')
def volume_price_strength(
    target: Optional[date] = Query(None, alias='date'),
    page: int = Query(1, ge=1),
    session: Session = Depends(get_session),
):
    try:
        return discover(session, target, page)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None

from datetime import datetime, date
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat, StrictBool, StrictInt
from sqlmodel import Session, select

from ..database import get_session
from ..models import HoldingReconciliationSnapshot, Stock
from ..validation import parse_iso_date
from ..services.journal_service import JournalService
from ..services import decision_review
from ..services import account_returns, holding_reconciliation, trade_drafts, trade_fees as fees

router = APIRouter()


@router.get('/cockpit')
def cockpit(session: Session = Depends(get_session)):
    return decision_review.cockpit(session)


@router.post('/plans')
def plan(body: decision_review.PlanInput, session: Session = Depends(get_session)):
    return decision_review.save_plan(session, body)


class Retire(BaseModel):
    code: str = Field(pattern=r'^[0-9]{6}$')
    previous: StrictInt = Field(gt=0)


@router.post('/plans/retire')
def retire(body: Retire, session: Session = Depends(get_session)):
    return decision_review.save_plan(session, body, retire=True)


@router.get('/discipline')
def discipline(session: Session = Depends(get_session)):
    return decision_review.execution_summary(session)


@router.get('/briefing/{day}')
def brief(day: date, session: Session = Depends(get_session)):
    return decision_review.briefing(session, day)


@router.get('/research/{code}')
def research(code: str, session: Session = Depends(get_session)):
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        raise HTTPException(422, '股票代码应为六位数字')
    return decision_review.fundamentals(session, code)


class NoteIn(BaseModel):
    content: str = ""
    codes: List[str] = []


@router.get('/fee-rates')
def get_rates():
    return fees.profile()


@router.put('/fee-rates')
def set_rates(body: fees.Rates):
    fees.RuntimeStore().write(fees.PROFILE, body.model_dump())
    return body


class TradeIn(BaseModel):
    fee_mode: Optional[fees.FeeMode] = None
    stock_code: str
    direction: str  # buy / sell
    price: float
    quantity: int
    fee: float = 0.0
    traded_at: AwareDatetime
    note: Optional[str] = None


class ImportedFill(BaseModel):
    fee_mode: Optional[fees.FeeMode] = None
    model_config = ConfigDict(extra='forbid')
    stock_code: str = Field(pattern=r'^[0-9]{6}$')
    direction: Literal['buy', 'sell']
    price: FiniteFloat = Field(strict=True, gt=0, lt=1e8)
    quantity: StrictInt = Field(gt=0, le=2_000_000_000)
    amount: FiniteFloat = Field(strict=True, gt=0, lt=1e13)
    fee: Optional[FiniteFloat] = Field(strict=True, ge=0, lt=1e8)
    traded_at: datetime


class FillBatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    items: list[ImportedFill] = Field(min_length=1, max_length=100)
    allow_pending_fees: StrictBool = False
    defer_oversells: StrictBool = False


class FillCommit(FillBatch):
    revision: str = Field(pattern=r'^[a-f0-9]{64}$')


class ConfirmDrafts(BaseModel):
    code: str = Field(pattern=r'^[0-9]{6}$')
    ids: list[str] = Field(min_length=1)
    revision: str = Field(pattern=r'^[a-f0-9]{64}$')


class TradeUpdate(BaseModel):
    fee_mode: Optional[fees.FeeMode] = None
    stock_code: Optional[str] = None
    direction: Optional[str] = None
    price: Optional[float] = None
    quantity: Optional[int] = None
    fee: Optional[float] = None
    traded_at: Optional[AwareDatetime] = None
    note: Optional[str] = None


class HoldingSnapshotRow(BaseModel):
    model_config = ConfigDict(extra='forbid')
    code: str = Field(pattern=r'^[0-9]{6}$')
    quantity: StrictInt = Field(ge=0, le=2_000_000_000)
    quantity_source: Literal['estimated', 'confirmed']
    market_value: Optional[FiniteFloat] = Field(default=None, ge=0, lt=1e13)
    cost_price: Optional[FiniteFloat] = Field(default=None, ge=0, lt=1e9)
    broker_pnl: Optional[FiniteFloat] = Field(default=None, gt=-1e13, lt=1e13)
    quote_price: Optional[FiniteFloat] = Field(default=None, gt=0, lt=1e9)


class HoldingAccountIn(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    total_assets: Optional[FiniteFloat] = Field(default=None, gt=0, lt=1e13)
    market_value: Optional[FiniteFloat] = Field(default=None, ge=0, lt=1e13)
    available_cash: Optional[FiniteFloat] = Field(default=None, ge=0, lt=1e13)
    daily_pnl: Optional[FiniteFloat] = Field(default=None, gt=-1e13, lt=1e13)
    net_transfer: Optional[FiniteFloat] = Field(default=None, gt=-1e13, lt=1e13)


class HoldingSnapshotIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    date: date
    captured_time: Optional[str] = Field(default=None, pattern=r'^(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?$')
    items: list[HoldingSnapshotRow] = Field(max_length=100)
    complete: StrictBool = False
    account: Optional[HoldingAccountIn] = None


def _parse_date(d: str) -> date:
    return parse_iso_date(d)


# ==================== 复盘笔记 ====================

@router.get("/note")
def get_note(date: str = Query(..., description="日期 YYYY-MM-DD"), session: Session = Depends(get_session)):
    service = JournalService()
    return service.get_note(_parse_date(date), session)


@router.put("/note")
def upsert_note(
    body: NoteIn,
    date: str = Query(..., description="日期 YYYY-MM-DD"),
    session: Session = Depends(get_session),
):
    service = JournalService()
    return service.upsert_note(_parse_date(date), body.content, body.codes, session)


@router.delete("/note")
def delete_note(date: str = Query(..., description="日期 YYYY-MM-DD"), session: Session = Depends(get_session)):
    service = JournalService()
    if not service.delete_note(_parse_date(date), session):
        raise HTTPException(status_code=404, detail="笔记不存在")
    return {"message": "已删除"}


@router.get("/note-dates")
def list_note_dates(
    year: int = Query(..., ge=1, le=9998),
    month: int = Query(..., ge=1, le=12),
    session: Session = Depends(get_session),
):
    """指定月份有笔记/有交易的日期（日历标记）"""
    service = JournalService()
    return {
        "note_dates": service.list_note_dates(year, month, session),
        "trade_dates": service.list_trade_dates(year, month, session),
    }


# ==================== 交易台账 ====================

@router.get("/trades")
def list_trades(
    code: Optional[str] = Query(None),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    session: Session = Depends(get_session),
):
    service = JournalService()
    return service.list_trades(
        session,
        code=code,
        start=_parse_date(start) if start else None,
        end=_parse_date(end) if end else None,
    )


@router.post("/trades")
def create_trade(body: TradeIn, session: Session = Depends(get_session)):
    service = JournalService()
    try:
        return service.create_trade(
            stock_code=body.stock_code,
            direction=body.direction,
            price=body.price,
            quantity=body.quantity,
            fee=body.fee,
            fee_mode=body.fee_mode,
            traded_at=body.traded_at,
            note=body.note,
            session=session,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post('/trade-import/preview')
def preview_fills(body: FillBatch, session: Session = Depends(get_session)):
    try:
        return JournalService().plan_fills(session, body.items, body.allow_pending_fees, body.defer_oversells)[0]
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


@router.post('/trade-import')
def import_fills(body: FillCommit, session: Session = Depends(get_session)):
    try:
        return JournalService().import_fills(session, body.items, body.allow_pending_fees, body.defer_oversells,
                                             body.revision)
    except ValueError as error:
        session.rollback()
        raise HTTPException(400, str(error)) from None


@router.get('/trade-drafts')
def list_drafts(session: Session = Depends(get_session)):
    return [group for group, _, _ in trade_drafts.groups(session)]


@router.post('/trade-drafts/confirm')
def confirm_drafts(body: ConfirmDrafts, session: Session = Depends(get_session)):
    try:
        return trade_drafts.confirm(session, body.code, body.ids, body.revision)
    except ValueError as error:
        session.rollback()
        raise HTTPException(400, str(error)) from None


@router.delete('/trade-drafts/{signature}')
def discard_draft(signature: str, session: Session = Depends(get_session)):
    return trade_drafts.discard(session, signature)


class CloseIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    total_assets: FiniteFloat = Field(strict=True, gt=0, lt=1e13)
    net_transfer: FiniteFloat = Field(strict=True, gt=-1e13, lt=1e13)
    revision: Optional[datetime] = None


@router.get('/account-returns')
def account_performance(session: Session = Depends(get_session)):
    return account_returns.report(session)


@router.put('/account-close/{day}')
def confirm_close(day: date, body: CloseIn, session: Session = Depends(get_session)):
    return account_returns.edit_close(session, day, body.revision, body.model_dump(exclude={'revision'}))


@router.delete('/account-close/{day}')
def revert_close(day: date, revision: datetime, session: Session = Depends(get_session)):
    return account_returns.edit_close(session, day, revision)


@router.get('/stocks/{code}')
def stock_history(code: str, session: Session = Depends(get_session)):
    from ..services.stock_journal import dossier
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        raise HTTPException(422, '股票代码应为六位数字')
    return dossier(session, code)


@router.get('/checks')
def journal_checks(session: Session = Depends(get_session)):
    from ..services.journal_checks import check
    return check(session)


@router.get('/trade-analysis')
def trade_analysis(session: Session = Depends(get_session)):
    from ..services.trade_analysis import analyze
    return analyze(session)


@router.put("/trades/{trade_id}")
def update_trade(trade_id: int, body: TradeUpdate, session: Session = Depends(get_session)):
    service = JournalService()
    try:
        result = service.update_trade(trade_id, session, **body.model_dump(exclude_unset=True))
    except ValueError as error:
        raise HTTPException(400, str(error))
    if result is None:
        raise HTTPException(status_code=404, detail="交易记录不存在")
    return result


@router.delete("/trades/{trade_id}")
def delete_trade(trade_id: int, session: Session = Depends(get_session)):
    service = JournalService()
    try:
        deleted = service.delete_trade(trade_id, session)
    except ValueError as error:
        raise HTTPException(400, str(error))
    if not deleted:
        raise HTTPException(status_code=404, detail="交易记录不存在")
    return {"message": "已删除"}


# ==================== 持仓与统计 ====================

@router.get('/holding-snapshots')
def holding_snapshots(session: Session = Depends(get_session)):
    return holding_reconciliation.snapshot_summaries(session)


@router.get('/holding-snapshots/stocks')
def holding_stock_catalog(session: Session = Depends(get_session)):
    return [{'code': code, 'name': name} for code, name in session.exec(select(Stock.code, Stock.name).order_by(Stock.code))]


@router.get('/holding-snapshots/{snapshot_id}')
def holding_snapshot(snapshot_id: int, session: Session = Depends(get_session)):
    record = session.get(HoldingReconciliationSnapshot, snapshot_id)
    if record is None:
        raise HTTPException(404, '没有找到这份持仓快照')
    return holding_reconciliation.snapshot_view(session, record)


@router.post('/holding-snapshots')
def create_holding_snapshot(body: HoldingSnapshotIn, session: Session = Depends(get_session)):
    try:
        return holding_reconciliation.save_snapshot(session, body.date, body.items, body.complete, body.account,
                                                    body.captured_time)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


@router.get("/positions")
def get_positions(session: Session = Depends(get_session)):
    """当前持仓（FIFO 成本）与浮动盈亏"""
    service = JournalService()
    return service.get_positions(session)


@router.get("/stats")
def get_stats(session: Session = Depends(get_session)):
    """整体盈亏统计：已实现盈亏、胜率、交易次数"""
    service = JournalService()
    return service.get_stats(session)

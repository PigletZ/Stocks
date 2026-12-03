"""关注记录按业务日期筛选；最新验证在数据库中对齐，不以最近 N 条代替待办。"""
from sqlalchemy import and_, exists, func, or_
from sqlmodel import select

from ..models import ReviewCondition, ReviewObservation, Stock
from .holding_scope import cutoff_for
from .verification_history import ranked_verifications

PENDING = ("待验证", "继续观察")


def observation_query(as_of, status="all", search="", reminders=False):
    statement = select(ReviewObservation).where(ReviewObservation.observation_date <= as_of)
    if reminders or status in ("pending", "due", "completed"):
        latest = ranked_verifications(as_of, cutoff_for(as_of))
        statement = statement.outerjoin(latest, and_(latest.c.observation_id == ReviewObservation.id, latest.c.rank == 1))
        pending = func.coalesce(latest.c.verdict, "待验证").in_(PENDING)
        if reminders:
            has_rule = exists(select(ReviewCondition.id).where(
                ReviewCondition.observation_id == ReviewObservation.id, ReviewCondition.effective_date <= as_of))
            statement = statement.where(or_(pending, and_(latest.c.verdict == "符合预期", has_rule)))
        elif status == "completed":
            statement = statement.where(~pending)
        else:
            statement = statement.where(pending)
            if status == "due":
                statement = statement.where(ReviewObservation.deadline <= as_of)
    if search.strip():
        keyword = search.strip()
        statement = statement.outerjoin(Stock, Stock.code == ReviewObservation.stock_code).where(or_(
            ReviewObservation.stock_code.contains(keyword, autoescape=True),
            Stock.name.contains(keyword, autoescape=True), ReviewObservation.reason.contains(keyword, autoescape=True)))
    return statement.order_by(ReviewObservation.deadline if status in ("pending", "due") or reminders
                              else ReviewObservation.observation_date.desc(), ReviewObservation.id.desc())


def query_count(session, statement):
    return session.exec(select(func.count()).select_from(statement.order_by(None).subquery())).one()


def chunks(items, size=200):
    for offset in range(0, len(items), size):
        yield items[offset:offset+size]


def latest_records(session, model, ids, date_column, as_of, recorded_before=None):
    result = {}
    for batch in chunks(ids):
        ranked = select(model.id.label("record_id"), func.row_number().over(
            partition_by=model.observation_id, order_by=(date_column.desc(), model.id.desc())).label("position"))\
            .where(model.observation_id.in_(batch), date_column <= as_of)
        if recorded_before is not None:
            clock=model.updated_at if hasattr(model,'updated_at') else model.created_at
            ranked=ranked.where(clock<recorded_before)
        ranked=ranked.subquery()
        rows = session.exec(select(model).join(ranked, model.id == ranked.c.record_id)
                            .where(ranked.c.position == 1)).all()
        result.update({row.observation_id: row for row in rows})
    return result

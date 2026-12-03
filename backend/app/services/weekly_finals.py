"""用户显式定稿：只追加已结束周，保留当时内容与导出字节。"""
import hashlib
import json
from datetime import date,timedelta
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from ..models import WeeklyReviewFinal
from .holding_scope import utc
from .weekly_review import WeeklyReview
from .weekly_exports import markdown,csv_export


class FinalConflict(ValueError):pass


def info(row):
    return {'id':row.id,'week_start':str(row.week_start),'version':row.version,
        'created_at':utc(row.created_at).isoformat(),'digest':row.digest}


def listing(session,week):
    start=week-timedelta(days=week.weekday())
    rows=session.exec(select(WeeklyReviewFinal.id,WeeklyReviewFinal.week_start,WeeklyReviewFinal.version,
        WeeklyReviewFinal.created_at,WeeklyReviewFinal.digest).where(WeeklyReviewFinal.week_start==start)
        .order_by(WeeklyReviewFinal.version.desc())).all()
    return [info(row) for row in rows]


def archive(session, page, page_size=12):
    final = WeeklyReviewFinal
    weeks = select(final.week_start.label('week_start'),
                   func.max(final.version).label('latest_version'),
                   func.count().label('versions')).group_by(final.week_start).subquery()
    total = session.exec(select(func.count()).select_from(weeks)).one()
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)
    rows = session.exec(
        select(final.id, final.week_start, final.version, final.created_at, final.digest, weeks.c.versions)
        .join(weeks, (weeks.c.week_start == final.week_start) & (weeks.c.latest_version == final.version))
        .order_by(final.week_start.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {'items': [{**info(row), 'week_end': str(row.week_start + timedelta(days=6)),
                       'versions': row.versions} for row in rows], 'page': page, 'pages': pages, 'total': total}


def read(session,final_id):
    row=session.get(WeeklyReviewFinal,final_id)
    if row is None:raise LookupError('定稿不存在')
    if hashlib.sha256(row.report_json.encode('utf-8')).hexdigest()!=row.digest:
        raise ValueError('定稿内容校验失败，请联系管理员检查备份')
    return row


def save(session,week,expected_version=0,service=None):
    service=service or WeeklyReview()
    report=service.get(session,week)
    if not report['can_finalize']:raise ValueError('本周尚未结束，请在下周保存定稿')
    start=date.fromisoformat(report['week_start'])
    latest=session.exec(select(func.max(WeeklyReviewFinal.version)).where(WeeklyReviewFinal.week_start==start)).one() or 0
    if latest!=expected_version:raise FinalConflict('已有新定稿，请刷新版本列表后重试')
    created=service.now.replace(tzinfo=None)
    report['final']={'version':latest+1,'created_at':utc(created).isoformat()}
    report['method'].append('本报为用户显式保存的定稿，内容和导出文件固定；后续资料变化仅影响实时汇总或新定稿，旧版保留。定稿不补全历史未知信息。')
    payload=json.dumps(report,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    row=WeeklyReviewFinal(week_start=start,version=latest+1,created_at=created,report_json=payload,
        markdown_text=markdown(report),csv_text=csv_export(report),digest=hashlib.sha256(payload.encode('utf-8')).hexdigest())
    session.add(row)
    try:session.commit()
    except IntegrityError:
        session.rollback()
        raise FinalConflict('该周已有新定稿，请刷新版本列表后重试') from None
    return {'report':report,'final':info(row)}

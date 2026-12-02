"""SQLite 同事务留存人工验证；不恢复升级前已被覆盖的内容。"""
from sqlalchemy import func
from sqlmodel import select
from ..models import ReviewVerification, ReviewVerificationVersion, WeeklyReviewFinal
from .review_records import chunks


def install(engine):
    if engine.dialect.name != 'sqlite':
        raise RuntimeError('人工验证版本仅支持当前 SQLite 部署')
    ReviewVerificationVersion.__table__.create(engine, checkfirst=True)
    WeeklyReviewFinal.__table__.create(engine, checkfirst=True)
    columns='verification_id,observation_id,review_date,verdict,explanation,updated_at,captured_at,legacy'
    with engine.begin() as db:
        # 留存目前仍存在的版本，实际更新时间沿用原记录，不虚构更早的修改。
        db.exec_driver_sql('''INSERT INTO review_verification_version ('''+columns+''')
            SELECT r.id,r.observation_id,r.review_date,r.verdict,r.explanation,r.updated_at,
                strftime('%Y-%m-%d %H:%M:%f','now'),1 FROM review_verification r
            WHERE NOT EXISTS (SELECT 1 FROM review_verification_version v WHERE v.verification_id=r.id)''')
        for event in ('INSERT','UPDATE'):
            condition='' if event=='INSERT' else '''WHEN OLD.verdict IS NOT NEW.verdict OR OLD.explanation IS NOT NEW.explanation
                OR OLD.updated_at IS NOT NEW.updated_at OR OLD.review_date IS NOT NEW.review_date'''
            db.exec_driver_sql('''CREATE TRIGGER IF NOT EXISTS capture_verification_'''+event.lower()+'''
                AFTER '''+event+''' ON review_verification '''+condition+''' BEGIN
                INSERT INTO review_verification_version ('''+columns+''') VALUES
                (NEW.id,NEW.observation_id,NEW.review_date,NEW.verdict,NEW.explanation,NEW.updated_at,
                strftime('%Y-%m-%d %H:%M:%f','now'),0); END''')
        for table in ('review_verification_version','weekly_review_final'):
            for event in ('UPDATE','DELETE'):
                db.exec_driver_sql(f'''CREATE TRIGGER IF NOT EXISTS immutable_{table}_{event.lower()}
                    BEFORE {event} ON {table} BEGIN SELECT RAISE(ABORT,'Saved review versions are immutable'); END''')


def known_verifications(session, ids, day, cutoff):
    """优先使用保留下来的版本；尚无版本的原记录供旧测试/迁移前读取兼容。"""
    result={}
    for batch in chunks(ids):
        ranked=select(ReviewVerificationVersion.id.label('rid'),func.row_number().over(
            partition_by=ReviewVerificationVersion.observation_id,
            order_by=(ReviewVerificationVersion.review_date.desc(),ReviewVerificationVersion.id.desc())).label('n')).where(
            ReviewVerificationVersion.observation_id.in_(batch),ReviewVerificationVersion.review_date<=day,
            ReviewVerificationVersion.updated_at<cutoff).subquery()
        rows=session.exec(select(ReviewVerificationVersion).join(ranked,ReviewVerificationVersion.id==ranked.c.rid).where(ranked.c.n==1)).all()
        candidates=list(rows)
        versioned=select(ReviewVerificationVersion.verification_id)
        candidates.extend(session.exec(select(ReviewVerification).where(ReviewVerification.observation_id.in_(batch),
            ReviewVerification.id.notin_(versioned),ReviewVerification.review_date<=day,ReviewVerification.updated_at<cutoff)).all())
        for row in candidates:
            old=result.get(row.observation_id)
            # 不同验证所属日仍以业务日期为先；同日用实际更新时间比较。
            if old is None or (row.review_date,row.updated_at,row.id)>(old.review_date,old.updated_at,old.id):
                result[row.observation_id]=row
    return result

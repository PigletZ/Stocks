"""SQLite 同事务留存人工验证；不恢复升级前已被覆盖的内容。"""
from sqlalchemy import func, literal, union_all
from sqlmodel import select
from ..models import ReviewVerification, ReviewVerificationVersion, WeeklyReviewFinal
from .holding_scope import cutoff_for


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


def ranked_verifications(day, cutoff, ids=None):
    """业务日期优先，同日使用在截止前实际保存的最新版本。"""
    version = ReviewVerificationVersion
    original = ReviewVerification

    def candidates(model, versioned):
        query = select(model.id, model.observation_id, model.review_date, model.updated_at,
                       model.verdict, model.explanation, literal(versioned).label('versioned')).where(
            model.review_date <= day, model.updated_at < cutoff)
        if ids is not None:
            query = query.where(model.observation_id.in_(ids))
        return query

    # 旧库中仍未版本化的原件也可读。一旦有版本，以版本表为准。
    unversioned = candidates(original, False).where(
        ~select(version.id).where(version.verification_id == original.id).exists())
    rows = union_all(candidates(version, True), unversioned).subquery()
    return select(rows, func.row_number().over(
        partition_by=rows.c.observation_id,
        order_by=(rows.c.review_date.desc(), rows.c.updated_at.desc(),
                  rows.c.versioned.desc(), rows.c.id.desc())).label('rank')).subquery()


def known_verifications(session, ids, day, cutoff=None):
    from .review_records import chunks

    cutoff = cutoff or cutoff_for(day)
    result = {}
    for batch in chunks(ids):
        ranked = ranked_verifications(day, cutoff, batch)
        for row in session.exec(select(*ranked.c).where(ranked.c.rank == 1)).all():
            result[row.observation_id] = row
    return result

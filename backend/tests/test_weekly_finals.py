import csv,io,json
from datetime import date,datetime,timedelta
from unittest.mock import Mock
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from test_weekly_guest import Shared
from app.models import ReviewVerification,ReviewVerificationVersion,WeeklyReviewFinal
from app.services import weekly_finals,verification_history
from app.services.weekly_review import WeeklyReview,markdown,csv_export
from app.services.revision_reminders import known_observations,cutoff_for


class WeeklyFinalTests(Shared):
    def report(self):
        notifications=Mock()
        notifications.get.return_value={'counts':{'groups_unread':0,'unread':0,'sources':{}}}
        return WeeklyReview(self.now,calendar=Mock(return_value=None),notifications=notifications)

    def test_final_is_immutable_and_new_version_retains_previous_files(self):
        observation=self.observation(day=date(2026,11,26),created=datetime(2026,11,26,1))
        week=date(2026,11,25);service=self.report()
        self.assertEqual(weekly_finals.listing(self.session,week),[])
        saved=weekly_finals.save(self.session,week,service=service)
        first=weekly_finals.read(self.session,saved['final']['id'])
        original=(first.report_json,first.markdown_text,first.csv_text)
        self.assertIsNone(saved['report']['summary']['unread_items'])
        self.assertIn('已保存定稿',first.markdown_text)
        observation.reason='changed after final';self.session.add(observation);self.session.commit()
        self.assertNotEqual(service.get(self.session,week)['new_observations'][0]['reason'],'original')
        self.assertEqual((first.report_json,first.markdown_text,first.csv_text),original)
        with self.assertRaises(weekly_finals.FinalConflict):weekly_finals.save(self.session,week,service=service)
        second=weekly_finals.save(self.session,week,1,service)
        self.assertEqual(second['final']['version'],2)
        self.assertEqual([r['version'] for r in weekly_finals.listing(self.session,week)],[2,1])
        archived=weekly_finals.archive(self.session,1)
        self.assertEqual(archived['total'],1)
        self.assertEqual(archived['items'][0]['id'],second['final']['id'])
        self.assertEqual(archived['items'][0]['versions'],2)
        self.assertEqual(weekly_finals.read(self.session,first.id).report_json,original[0])
        with self.assertRaises(LookupError):weekly_finals.read(self.session,9999)

    def test_current_week_sunday_and_future_cannot_be_finalized(self):
        service=self.report()
        with self.assertRaises(ValueError):weekly_finals.save(self.session,self.day,service=service)
        with self.assertRaises(ValueError):weekly_finals.save(self.session,date(2099,1,1),service=service)
        sunday=WeeklyReview(self.now+timedelta(days=5),calendar=Mock(return_value=None),notifications=Mock())
        sunday.notifications.get.return_value={'counts':{'groups_unread':0,'unread':0,'sources':{}}}
        report=sunday.get(self.session,date(2026,12,6))
        self.assertFalse(report['partial']);self.assertFalse(report['can_finalize'])
        with self.assertRaises(ValueError):weekly_finals.save(self.session,date(2026,12,6),service=sunday)
        self.assertEqual(self.session.exec(select(WeeklyReviewFinal)).all(),[])

    def test_install_preserves_schema_and_blocks_rewriting_saved_versions(self):
        with self.engine.connect() as db:
            before=dict(db.execute(text("SELECT name,sql FROM sqlite_master WHERE type='table'")).all())
        verification_history.install(self.engine);verification_history.install(self.engine)
        with self.engine.connect() as db:
            after=dict(db.execute(text("SELECT name,sql FROM sqlite_master WHERE type='table'")).all())
        self.assertEqual(before,after)
        saved=weekly_finals.save(self.session,date(2026,11,25),service=self.report())
        for sql in ('UPDATE weekly_review_final SET digest=\'changed\'','DELETE FROM weekly_review_final'):
            with self.assertRaises(IntegrityError):self.session.execute(text(sql));self.session.commit()
            self.session.rollback()
        row=weekly_finals.read(self.session,saved['final']['id'])
        self.assertEqual(json.loads(row.report_json)['final']['version'],1)

    def test_chinese_exports_flatten_metrics_and_guard_all_cells(self):
        self.observation(day=date(2026,11,26),created=datetime(2026,11,26,1),reason='=formula')
        report=self.report().get(self.session,date(2026,11,25))
        row=report['new_observations'][0];row['code']=' @formula';row['verdict']='\t=bad';row['criterion']='+danger';row['explanation']='<script>bad</script>'
        report['signal_feedback']=[{'rating':'noise','comment':'-unsafe','kind':'daily_move','date':'2026-11-25','created_at':self.now.isoformat()}]
        rows=list(csv.reader(io.StringIO(csv_export(report).lstrip('\ufeff'))))
        for record in rows:
            for cell in record:self.assertFalse(cell.lstrip().startswith(('=','+','-','@')))
        self.assertEqual(next(r[6] for r in rows if len(r)>6 and r[5]=='未处理事项'),'未知')
        self.assertEqual(next(r[6] for r in rows if len(r)>6 and r[5]=='首次记录触发轮次'),'0')
        output=markdown(report)
        self.assertIn('重复／干扰',output);self.assertNotIn('new_observations',output);self.assertNotIn('<script>',output)
        self.assertIn('北京时间',output);self.assertIn('官方交易日历',output)


class VerificationHistoryTests(Shared):
    def test_legacy_baseline_idempotence_update_cutoff_and_rollback(self):
        observation=self.observation(day=date(2026,11,26),created=datetime(2026,11,26,1))
        current=ReviewVerification(observation_id=observation.id,review_date=date(2026,11,27),verdict='继续观察',explanation='old basis',updated_at=datetime(2026,11,27,1))
        self.session.add(current);self.session.commit()
        verification_history.install(self.engine);verification_history.install(self.engine)
        baseline=self.session.exec(select(ReviewVerificationVersion)).one();self.assertTrue(baseline.legacy)
        current.verdict='符合预期';current.explanation='new basis';current.updated_at=datetime(2026,11,30,1)
        self.session.add(current);self.session.commit()
        versions=self.session.exec(select(ReviewVerificationVersion).order_by(ReviewVerificationVersion.id)).all()
        self.assertEqual([v.verdict for v in versions],['继续观察','符合预期']);self.assertFalse(versions[-1].legacy)
        rows,known=known_observations(self.session,date(2026,11,29),cutoff_for(date(2026,11,29),self.now))
        self.assertEqual(known[observation.id].explanation,'old basis')
        from app.services.review_tracking import list_observations,observation_detail
        from app.services.review_assistant import ReviewAssistant
        from app.services.outcome_review import OutcomeReview
        as_of=date(2026,11,29)
        assistant=ReviewAssistant(calendar=Mock(return_value=None))
        listing=list_observations(self.session,as_of,assistant=assistant)
        self.assertEqual(listing['items'][0]['explanation'],'old basis')
        self.assertEqual(observation_detail(self.session,observation,as_of,assistant)['observation']['explanation'],'old basis')
        outcome=OutcomeReview(self.now,calendar=Mock(return_value=None)).get(self.session,as_of,source='observations')
        self.assertEqual(outcome['items'][0]['verdict'],'继续观察')
        self.assertEqual(WeeklyReview(self.now,calendar=Mock(return_value=None)).get(self.session,as_of)['verification_updates'][0]['explanation'],'old basis')
        rows,known=known_observations(self.session,self.day,cutoff_for(self.day,self.now))
        self.assertEqual(known[observation.id].explanation,'new basis')
        current.explanation='rolled back';self.session.add(current);self.session.flush();self.session.rollback()
        self.assertEqual(len(self.session.exec(select(ReviewVerificationVersion)).all()),2)
        with self.assertRaises(IntegrityError):self.session.execute(text('DELETE FROM review_verification_version'))
        self.session.rollback()

    def test_insert_same_day_multiple_updates_do_not_rewrite_baseline(self):
        observation=self.observation();verification_history.install(self.engine)
        current=ReviewVerification(observation_id=observation.id,review_date=self.day,verdict='继续观察',explanation='first',updated_at=datetime(2026,12,1,1))
        self.session.add(current);self.session.commit()
        current.explanation='second';current.updated_at=datetime(2026,12,1,2);self.session.add(current);self.session.commit()
        self.assertEqual([r.explanation for r in self.session.exec(select(ReviewVerificationVersion).order_by(ReviewVerificationVersion.id)).all()],['first','second'])
        cutoff=datetime(2026,12,1,1,30)
        known=verification_history.known_verifications(self.session,[observation.id],self.day,cutoff)
        self.assertEqual(known[observation.id].explanation,'first')

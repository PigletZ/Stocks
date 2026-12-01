import csv,io,json,os,tempfile,unittest
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import Mock,patch
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import SQLModel,Session,create_engine,select

with patch.dict(os.environ,{'AUTH_USERNAME':'test-user','AUTH_PASSWORD':'test-only','AUTH_SECRET':'test-signing-key-'*3}):
    from app import auth,database
    from app.access import guest_read_only
    from app.models import (Stock,StockDailyQuote,Holding,DataRevision,RevisionReminderState,
        ReviewObservation,ReviewVerification,ShortTermEvent,SignalFeedback)
    from app.services import revision_reminders as revisions
    from app.services.weekly_review import WeeklyReview,markdown,csv_export
    from app.services.tushare_client import TushareClient,TushareError
    from app.services.runtime_state import RuntimeStore


class Shared(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://');SQLModel.metadata.create_all(self.engine)
        self.session=Session(self.engine);self.addCleanup(self.engine.dispose);self.addCleanup(self.session.close)
        self.now=datetime(2026,12,1,10,tzinfo=timezone.utc);self.day=date(2026,12,1)
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        p=patch('app.config.settings.system_state_dir',str(Path(directory.name)/'state'));p.start();self.addCleanup(p.stop)
        self.session.add(Stock(code='600519',name='Private Example',exchange='SH'));self.session.commit()

    def observation(self,day=date(2026,11,30),deadline=date(2026,12,5),created=None,reason='original'):
        row=ReviewObservation(stock_code='600519',observation_date=day,deadline=deadline,reason=reason,criterion='verify',created_at=created or datetime(2026,11,30,1))
        self.session.add(row);self.session.commit();return row

    def revision(self,source='stock_quotes',code='600519',before=100,after=110):
        field='f_ann_date' if source=='financial_income' else 'factor' if source=='stock_factors' else 'close'
        row=DataRevision(source=source,subject=code,business_date=date(2026,11,30),before_json=json.dumps({field:before}),after_json=json.dumps({field:after}),captured_at=self.now.replace(tzinfo=None)-timedelta(hours=1))
        self.session.add(row);self.session.commit();return row


class RevisionReminderTests(Shared):
    def test_only_relevant_material_changes_appear_and_reads_do_not_write(self):
        self.observation();row=self.revision();self.revision(code='600001');self.revision('financial_income',before='20261101',after='20261102');self.revision('stock_factors',before='1',after='1.0')
        result=revisions.collect(self.session,self.day,now=self.now)
        self.assertEqual(len(result),1);self.assertEqual(result[0]['revision']['latest_revision_id'],row.id)
        self.assertEqual(self.session.exec(select(RevisionReminderState)).all(),[])

    def test_processing_old_visible_version_never_swallows_a_new_revision(self):
        self.observation();old=self.revision();new=self.revision(before=110,after=120)
        revisions.mark(self.session,old.id,self.day,'read',self.now)
        view=revisions.collect(self.session,self.day,now=self.now+timedelta(seconds=1))[0]
        self.assertTrue(view['unread']);self.assertEqual(view['revision']['records'],2)
        revisions.mark(self.session,new.id,self.day,'read',self.now+timedelta(seconds=2))
        self.assertFalse(revisions.collect(self.session,self.day,now=self.now+timedelta(seconds=3))[0]['unread'])
        third=self.revision(before=120,after=130)
        self.assertTrue(revisions.collect(self.session,self.day,now=self.now+timedelta(seconds=4))[0]['unread'])
        revisions.mark(self.session,third.id,self.day,'ignore',self.now+timedelta(seconds=5))
        self.assertEqual(revisions.collect(self.session,self.day,now=self.now+timedelta(seconds=6))[0]['state'],'ignored')

    def test_holdings_work_without_pending_observation_and_historical_handling_is_rejected(self):
        self.session.add(Holding(stock_code='600519',cost_price=100,quantity=100,updated_at=self.now.replace(tzinfo=None)-timedelta(hours=2)));self.session.commit()
        row=self.revision();result=revisions.collect(self.session,self.day,now=self.now)
        self.assertEqual(result[0]['holding']['quantity'],100)
        self.assertEqual(revisions.collect(self.session,self.day-timedelta(days=1),now=self.now),[])
        with self.assertRaises(ValueError):revisions.mark(self.session,row.id,self.day-timedelta(days=1),'read',self.now)

    def test_completed_observation_is_not_an_active_revision_subscription(self):
        observation=self.observation();self.revision()
        self.session.add(ReviewVerification(observation_id=observation.id,review_date=date(2026,11,30),verdict='符合预期',explanation='done',updated_at=datetime(2026,11,30,2)));self.session.commit()
        self.assertEqual(revisions.collect(self.session,self.day,now=self.now),[])


class WeeklyTests(Shared):
    def report(self):
        notifications=Mock();notifications.get.return_value={'counts':{'groups_unread':2,'unread':3,'sources':{'review':1,'revision':2}}}
        return WeeklyReview(self.now,calendar=Mock(return_value=None),notifications=notifications),notifications

    def test_shanghai_week_boundary_backfill_and_next_week_tasks(self):
        self.observation(day=date(2026,11,28),deadline=date(2026,12,8),created=datetime(2026,11,29,17))
        self.observation(day=date(2026,11,27),deadline=date(2026,12,2),created=datetime(2026,11,29,15))
        self.observation(day=date(2026,11,29),deadline=date(2026,12,3),created=datetime(2026,12,2,1))
        service,_=self.report();result=service.get(self.session,self.day)
        self.assertEqual(result['week_start'],'2026-11-30');self.assertTrue(result['partial'])
        self.assertEqual(result['summary']['new_observations'],1);self.assertEqual(result['summary']['late_observations'],1)
        self.assertEqual(result['summary']['remaining'],1);self.assertEqual(result['summary']['next_week'],1)
        self.assertFalse(result['coverage']['calendar_known']);self.assertIsNone(result['coverage']['market_days'])

    def test_feedback_last_mark_per_cycle_and_withdrawal_are_not_duplicated(self):
        event=ShortTermEvent(event_key='example',business_date=date(2026,11,30),mode='close',category='stock',subject='600519',kind='daily_move',title='original',level=1,cycle=1,active=True,notify=True,notify_after=datetime(2026,11,30,1),snapshot_json='{}',detected_at=datetime(2026,11,30,1))
        self.session.add(event);self.session.commit()
        for rating,day,created in [('noise',date(2026,11,30),datetime(2026,11,30,2)),('clear',self.day,datetime(2026,12,1,2)),('incorrect',self.day,datetime(2026,12,2,2))]:
            self.session.add(SignalFeedback(event_id=event.id,rating=rating,effective_date=day,created_at=created,comment='reason'))
        self.session.commit();service,_=self.report();result=service.get(self.session,self.day)
        self.assertEqual(result['summary']['signal_feedback'],{'useful':0,'noise':0,'incorrect':0,'clear':1})
        self.assertEqual(result['summary']['trigger_cycles'],1)

    def test_historical_unknown_counts_and_later_verification_are_not_backfilled(self):
        observation=self.observation(day=date(2026,11,26),created=datetime(2026,11,26,1))
        self.session.add(ReviewVerification(observation_id=observation.id,review_date=date(2026,11,27),verdict='符合预期',updated_at=datetime(2026,11,30,1)));self.session.commit()
        service,notifications=self.report();result=service.get(self.session,date(2026,11,25))
        self.assertEqual(result['week_start'],'2026-11-23');self.assertIsNone(result['summary']['unread_items']);notifications.get.assert_not_called()
        self.assertEqual(result['summary']['verification_updates'],0)
        with self.assertRaises(ValueError):service.get(self.session,date(2026,12,14))

    def test_exports_preserve_zero_counts_and_escape_spreadsheet_formulas(self):
        self.observation(reason='=HYPERLINK("example")')
        service,_=self.report();result=service.get(self.session,self.day)
        rows=list(csv.reader(io.StringIO(csv_export(result))))
        entry=next(row for row in rows if row[0]=='new_observations')
        self.assertTrue(entry[6].startswith("'="))
        zero=next(row for row in rows if len(row)>6 and row[5]=='late_observations');self.assertEqual(zero[6],'0')
        self.assertIn('每周复盘',markdown(result))


class GuestTests(Shared):
    def test_guest_tokens_are_signed_separate_and_revocable_without_breaking_admin(self):
        with patch.object(auth.settings,'guest_enabled',True):
            token=auth.create_token('访客','guest')['token'];self.assertEqual(auth.principal(token)['role'],'guest')
            raw,signature=token.split('.');payload=auth._b64decode(raw);payload['r']='admin'
            self.assertIsNone(auth.principal(auth._b64encode(payload)+'.'+signature))
        with patch.object(auth.settings,'guest_enabled',False):self.assertIsNone(auth.principal(token))
        admin=auth.create_token(auth.settings.auth_username)['token'];self.assertEqual(auth.verify_token(admin),auth.settings.auth_username)

    def test_guest_cannot_call_data_source_even_with_direct_adapter_access(self):
        token=guest_read_only.set(True)
        try:
            with patch('app.services.tushare_client.requests.post') as post:
                with self.assertRaises(TushareError):TushareClient('test-only').query('daily')
                post.assert_not_called()
        finally:guest_read_only.reset(token)

    def test_read_only_database_connection_does_not_poison_subsequent_admin_requests(self):
        with patch.object(database,'engine',self.engine):
            token=guest_read_only.set(True);iterator=database.get_session()
            try:
                session=next(iterator)
                with self.assertRaises(OperationalError):session.execute(text("UPDATE stock SET name='changed'"))
            finally:iterator.close();guest_read_only.reset(token)
            iterator=database.get_session();session=next(iterator)
            session.execute(text("UPDATE stock SET name='admin update'"));session.commit();iterator.close()
        self.session.expire_all();self.assertEqual(self.session.exec(select(Stock.name)).one(),'admin update')

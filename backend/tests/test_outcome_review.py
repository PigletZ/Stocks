import json
import unittest
from datetime import date,datetime,timedelta,timezone
from unittest.mock import Mock,patch
from pydantic import ValidationError
from sqlalchemy import delete,func
from sqlmodel import select
import test_system as fixtures
from app.models import (Stock,StockDailyQuote,StockAdjustmentFactor,ShortTermEvent,ShortTermEventState,
    SignalFeedback,ReviewObservation,ReviewVerification)
from app.services.short_term import candidate,persist
from app.services.notifications import NotificationService
from app.services.outcome_review import OutcomeReview
from app.services import signal_feedback
from app.routers.notifications import feedback,feedback_history


class OutcomeTests(unittest.TestCase):
    setUp=fixtures.SystemTests.setUp

    def calendar(self,start,end):
        dates=[date(2026,11,n) for n in (9,10,11,12,13,16,17,18,19)]
        return [day for day in dates if start<=day<=end],self.now

    def outcomes(self,now=None,calendar=None):return OutcomeReview(now or self.now,calendar or self.calendar)

    def notifications(self):
        assistant=Mock();assistant.dashboard.return_value={'reminders':[],'scope_count':0}
        return NotificationService(self.now,assistant)

    def signal(self,day=None,level=1,actual='6',kind='daily_move',mode='close',active=True,notify=True,recorded=None):
        day=day or date(2026,11,10);recorded=recorded or datetime.combine(day,datetime.min.time()).replace(tzinfo=timezone.utc)+timedelta(hours=8)
        item=candidate(day,mode,kind,'600519','fixture',level,actual,'0','original rule',recorded.isoformat(),triggered=active)
        persist(self.session,[item],recorded,notify=notify)
        return self.session.exec(select(ShortTermEvent).order_by(ShortTermEvent.id.desc()).limit(1)).first()

    def quote(self,day,close,factor='1'):
        self.session.add(StockDailyQuote(stock_code='600519',trade_date=day,close=close))
        if factor is not None:self.session.add(StockAdjustmentFactor(stock_code='600519',trade_date=day,factor=factor))
        self.session.commit()

    def prices(self):
        self.quote(date(2026,11,10),10,'2')
        self.quote(date(2026,11,11),6,'4')
        self.quote(date(2026,11,13),5,'4')
        self.quote(date(2026,11,17),4,'4')

    def test_grouping_combines_cross_day_records_without_changing_raw_count(self):
        self.signal();self.signal(date(2026,11,11))
        before=self.session.exec(select(ShortTermEvent)).all();snapshots={row.id:row.snapshot_json for row in before}
        view=self.notifications().get(self.session,grouped=True)
        self.assertEqual(view['counts']['unread'],2);self.assertEqual(view['counts']['groups_unread'],1)
        self.assertEqual(view['total'],1);self.assertEqual(view['record_total'],2)
        self.assertEqual(view['groups'][0]['preview']['date'],'2026-11-11')
        self.assertEqual(len(view['groups'][0]['items']),2)
        self.assertEqual(snapshots,{row.id:row.snapshot_json for row in self.session.exec(select(ShortTermEvent)).all()})
        self.assertFalse(self.session.exec(select(ShortTermEventState)).all())

    def test_direction_level_mode_and_retrigger_not_hidden_in_same_group(self):
        self.signal();self.signal(date(2026,11,11),actual='-6')
        self.signal(date(2026,11,12),level=2);self.signal(date(2026,11,13),mode='intraday')
        self.signal(date(2026,11,16));self.signal(date(2026,11,16),active=False)
        self.signal(date(2026,11,16))
        view=self.notifications().get(self.session,grouped=True)
        self.assertEqual(view['total'],5)
        self.assertEqual(sum(row['retriggered'] for row in view['groups']),1)

    def test_group_ack_only_changes_selected_record_and_keeps_remaining_unread(self):
        old=self.signal();new=self.signal(date(2026,11,11))
        from app.routers.short_term import StateInput,change_state
        change_state(new.id,StateInput(date=new.business_date,action='read'),self.session)
        view=self.notifications().get(self.session,grouped=True)
        self.assertEqual(view['counts']['unread'],1);self.assertEqual(view['counts']['groups_unread'],1)
        self.assertEqual(view['groups'][0]['preview']['event']['id'],old.id)
        flat=self.notifications().get(self.session,state='all')
        self.assertEqual(len(flat['items']),2)

    def test_group_pagination_is_complete_and_filters_apply_before_grouping(self):
        self.signal();self.signal(date(2026,11,11));self.signal(date(2026,11,12),level=2)
        view=self.notifications().get(self.session,grouped=True,page_size=1,page=2)
        self.assertEqual(view['pages'],2);self.assertEqual(view['record_total'],3)
        self.assertEqual(sum(row['records'] for row in view['groups']),2)
        self.assertFalse(self.notifications().get(self.session,source='etf',grouped=True)['groups'])

    def test_recent_focus_retains_all_review_tasks_and_preserves_old_records(self):
        self.signal();self.signal(date(2026,11,18));self.signal(date(2026,11,19))
        assistant=Mock();assistant.dashboard.return_value={'scope_count':1,'reminders':[{'key':'old-task','kind':'due',
            'level':'attention','title':'due','message':'due','observation_id':1,'code':'600519','name':'fixture',
            'deadline':'2026-11-01','hidden':False,'snooze_until':None}]}
        service=NotificationService(self.now,assistant,self.calendar)
        view=service.get(self.session,grouped=True,focus='recent')
        self.assertTrue(view['focus']['applied']);self.assertEqual(view['focus']['dates'],['2026-11-17','2026-11-18','2026-11-19'])
        self.assertEqual(view['focus']['older_unread'],1);self.assertEqual(view['counts']['unread'],3)
        self.assertEqual(view['counts']['sources']['review'],1)
        self.assertEqual(service.get(self.session,focus='all')['counts']['unread'],4)
        self.assertFalse(self.session.exec(select(ShortTermEventState)).all())

    def test_recent_focus_with_unknown_calendar_shows_full_window(self):
        self.signal()
        service=self.notifications();service.calendar=lambda *args:None
        view=service.get(self.session,focus='recent')
        self.assertFalse(view['focus']['applied']);self.assertEqual(view['counts']['unread'],1)
        self.assertEqual(view['focus']['older_unread'],0)

    def test_returns_use_exact_trading_days_and_corresponding_adjustment_factors(self):
        self.signal();self.prices()
        view=self.outcomes().get(self.session,self.now.date())
        row=view['items'][0]
        self.assertEqual([row['outcomes'][str(n)]['target_date'] for n in (1,3,5)],['2026-11-11','2026-11-13','2026-11-17'])
        self.assertEqual([row['outcomes'][str(n)]['change_pct'] for n in (1,3,5)],[20,0,-20])
        self.assertEqual(view['summary']['horizons']['1']['valid'],1)
        self.assertEqual(view['summary']['horizons']['3']['flat'],1)
        self.assertEqual(view['summary']['horizons']['5']['down'],1)

    def test_missing_factor_is_unknown_price_not_zero_return(self):
        self.signal();self.prices()
        self.session.exec(delete(StockAdjustmentFactor).where(StockAdjustmentFactor.trade_date==date(2026,11,13)));self.session.commit()
        view=self.outcomes().get(self.session,self.now.date());point=view['items'][0]['outcomes']['3']
        self.assertEqual(point['status'],'missing');self.assertIsNone(point['change_pct'])
        self.assertIn('目标日复权因子',point['missing'])
        self.assertIsNone(view['summary']['horizons']['3']['mean_pct'])
        self.assertEqual(view['summary']['horizons']['1']['valid'],1)

    def test_no_nearest_price_or_weekday_guess_for_weekend(self):
        self.signal(date(2026,11,13));self.quote(date(2026,11,13),10)
        self.quote(date(2026,11,15),100);self.quote(date(2026,11,16),11)
        view=self.outcomes().get(self.session,self.now.date())
        self.assertEqual(view['items'][0]['outcomes']['1']['target_date'],'2026-11-16')
        self.assertEqual(view['items'][0]['outcomes']['1']['change_pct'],10)
        self.session.exec(delete(StockDailyQuote).where(StockDailyQuote.trade_date==date(2026,11,16)));self.session.commit()
        self.assertEqual(self.outcomes().get(self.session,self.now.date())['items'][0]['outcomes']['1']['status'],'missing')

    def test_calendar_unknown_keeps_all_horizons_unknown(self):
        self.signal();self.prices()
        view=self.outcomes(calendar=lambda *args:None).get(self.session,self.now.date())
        self.assertFalse(view['calendar_known'])
        self.assertTrue(all(point['status']=='unknown' for point in view['items'][0]['outcomes'].values()))
        self.assertIsNone(view['summary']['horizons']['1']['median_pct'])

    def test_intraday_asof_does_not_use_unclosed_daily_quote(self):
        self.signal(date(2026,11,18));self.quote(date(2026,11,18),10);self.quote(date(2026,11,19),11)
        now=self.now.replace(hour=6)
        view=self.outcomes(now).get(self.session,self.now.date())
        self.assertEqual(view['closed_through'],'2026-11-18')
        self.assertEqual(view['items'][0]['outcomes']['1']['status'],'pending')
        self.assertIsNone(view['summary']['horizons']['1']['mean_pct'])

    def test_future_observations_and_future_verifications_do_not_leak_into_asof(self):
        self.session.add(ReviewObservation(stock_code='600519',observation_date=date(2026,11,10),deadline=date(2026,11,17),reason='original',criterion='original criterion',created_at=datetime(2026,11,10,8)))
        self.session.add(ReviewObservation(stock_code='600519',observation_date=date(2026,11,20),deadline=date(2026,11,25),reason='future',criterion='future'))
        self.session.commit();observation=self.session.exec(select(ReviewObservation).order_by(ReviewObservation.id).limit(1)).first()
        self.session.add(ReviewVerification(observation_id=observation.id,review_date=date(2026,11,20),verdict='符合预期'));self.session.commit()
        self.prices();view=self.outcomes().get(self.session,self.now.date(),source='observations')
        self.assertEqual(view['total'],1);self.assertEqual(view['items'][0]['verdict'],'待验证')
        self.assertEqual(view['items'][0]['criterion'],'original criterion')

    def test_late_and_shanghai_midnight_entries_are_separate_from_summary(self):
        self.signal(recorded=datetime(2026,11,10,16,tzinfo=timezone.utc));self.prices()
        view=self.outcomes().get(self.session,self.now.date())
        self.assertEqual(view['summary']['samples'],1);self.assertEqual(view['summary']['late'],1)
        self.assertEqual(view['summary']['included'],0)
        self.assertEqual(view['items'][0]['outcomes']['1']['status'],'valid')
        self.assertEqual(view['summary']['horizons']['1']['valid'],0)

    def test_upgrade_uses_first_trigger_and_feedback_can_reference_later_version(self):
        first=self.signal();upgraded=self.signal(level=2,recorded=datetime(2026,11,10,8,5,tzinfo=timezone.utc))
        self.prices();signal_feedback.save(self.session,upgraded,signal_feedback.FeedbackInput(date=self.now.date(),rating='incorrect',comment='manual reason'))
        view=self.outcomes().get(self.session,self.now.date())
        self.assertEqual(view['total'],1);self.assertEqual(view['items'][0]['id'],first.id)
        self.assertEqual(view['items'][0]['feedback']['event_id'],upgraded.id)
        self.assertEqual(view['summary']['feedback']['incorrect'],1)

    def test_initialization_non_stock_and_future_triggers_are_not_priced(self):
        self.signal(notify=False);self.signal(date(2026,11,20))
        item=candidate(date(2026,11,10),'close','market','market','market',1,'2','1','rule',self.now.isoformat(),category='market')
        persist(self.session,[item],datetime(2026,11,10,8,tzinfo=timezone.utc))
        view=self.outcomes().get(self.session,self.now.date())
        self.assertEqual(view['total'],0);self.assertEqual(view['summary']['excluded_non_stock'],1)

    def test_matured_missing_and_pending_have_separate_denominators(self):
        self.signal(date(2026,11,18));self.quote(date(2026,11,18),10)
        view=self.outcomes().get(self.session,self.now.date())
        self.assertEqual(view['summary']['horizons']['1']['matured'],1)
        self.assertEqual(view['summary']['horizons']['1']['missing'],1)
        self.assertEqual(view['summary']['horizons']['3']['pending'],1)

    def test_feedback_is_append_only_idempotent_and_independent_of_state_and_prices(self):
        event=self.signal();before=event.snapshot_json
        body=signal_feedback.FeedbackInput(date=self.now.date(),rating='noise',comment='repeat')
        first=feedback(event.id,body,self.session);again=feedback(event.id,body,self.session)
        self.assertEqual(first['id'],again['id'])
        feedback(event.id,signal_feedback.FeedbackInput(date=self.now.date(),rating='clear'),self.session)
        history=feedback_history(event.id,self.now.date(),1,self.session)
        self.assertEqual(history['total'],2);self.assertEqual(history['items'][0]['rating'],'clear')
        self.assertEqual(self.session.get(ShortTermEvent,event.id).snapshot_json,before)
        self.assertFalse(self.session.exec(select(ShortTermEventState)).all())
        self.assertEqual(self.notifications().get(self.session)['counts']['unread'],1)

    def test_feedback_invalid_empty_wrong_date_and_missing_event_are_rejected(self):
        from fastapi import HTTPException
        event=self.signal()
        with self.assertRaises(ValidationError):signal_feedback.FeedbackInput(date=self.now.date(),rating='incorrect',comment=' ')
        with self.assertRaises(HTTPException):feedback(event.id,signal_feedback.FeedbackInput(date=date(2099,1,1),rating='noise'),self.session)
        with self.assertRaises(HTTPException):feedback(event.id,signal_feedback.FeedbackInput(date=date(2026,11,9),rating='noise'),self.session)
        with self.assertRaises(HTTPException):feedback(999999,signal_feedback.FeedbackInput(date=self.now.date(),rating='noise'),self.session)

    def test_feedback_future_effective_date_is_not_shown_earlier(self):
        event=self.signal()
        signal_feedback.save(self.session,event,signal_feedback.FeedbackInput(date=date(2026,11,19),rating='noise'))
        self.assertFalse(signal_feedback.latest(self.session,[event.id],date(2026,11,18)))
        self.assertFalse(self.outcomes().get(self.session,date(2026,11,18))['items'][0]['feedback'])

    def test_filtered_pagination_and_empty_scope_do_not_fabricate_statistics(self):
        self.signal();self.signal(kind='daily_amount')
        view=self.outcomes().get(self.session,self.now.date(),kind='daily_amount',page=99,page_size=1)
        self.assertEqual(view['total'],1);self.assertEqual(view['page'],1)
        self.assertEqual(view['items'][0]['kind'],'daily_amount')
        empty=self.outcomes().get(self.session,self.now.date(),kind='absent')
        self.assertIsNone(empty['summary']['horizons']['1']['mean_pct']);self.assertEqual(empty['total'],0)

    def test_read_only_paths_never_call_external_sources_or_modify_feedback(self):
        self.signal();self.prices()
        with patch('app.services.tushare_client.requests.post') as network:
            self.outcomes().get(self.session,self.now.date());self.notifications().get(self.session,grouped=True)
        network.assert_not_called()
        self.assertEqual(self.session.exec(select(func.count()).select_from(SignalFeedback)).one(),0)
        with self.assertRaises(ValueError):self.outcomes().get(self.session,date(2099,1,1))


if __name__=='__main__':unittest.main()

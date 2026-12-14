import unittest
from datetime import datetime,timedelta
from unittest.mock import Mock,patch
from pydantic import ValidationError
from sqlmodel import select
import test_system as fixtures
from app.models import (Holding,TradeJournal,Stock,WatchlistItem,ReviewObservation,
    ShortTermEventState,ReviewReminderState)
from app.services.holding_scope import positions
from app.services.short_term import (ShortTermSettings,monitoring_scope,pool,candidate,persist,attach_holding_scope)
from app.services.notifications import NotificationService
from app.services.review_assistant import ReviewAssistant
from app.services.runtime_state import SystemPreferences,save_preferences
from app.services.minute_budget import capability
from app.routers.short_term import (StateInput,change_state,saved_event,save_settings,
    HoldingScopeInput,save_holding_scope)


class NotificationTests(unittest.TestCase):
    setUp=fixtures.SystemTests.setUp

    def stock(self,code='600519'):
        self.session.add(Stock(code=code,name=code,exchange='SH'));self.session.commit()

    def trade(self,code='600519',quantity=100,direction='buy',at=None):
        row=TradeJournal(stock_code=code,quantity=quantity,direction=direction,price=10,
            traded_at=at or (self.now-timedelta(hours=1)).replace(tzinfo=None),
            created_at=(self.now-timedelta(hours=1)).replace(tzinfo=None))
        self.session.add(row);self.session.commit();return row

    def manual(self,code='600519',quantity=200):
        self.session.add(Holding(stock_code=code,quantity=quantity,cost_price=10,
            updated_at=(self.now-timedelta(hours=2)).replace(tzinfo=None)));self.session.commit()

    def notification_service(self,real=False):
        assistant=ReviewAssistant(calendar=lambda start,end:([self.now.date()],self.now)) if real else Mock()
        if not real:assistant.dashboard.return_value={'reminders':[],'scope_count':0}
        return NotificationService(self.now,assistant)

    def signal(self,kind='daily_move',code='600519',level=1,day=None,active=True,notify=True):
        item=candidate(day or self.now.date(),'close',kind,code,'fixture '+kind,level,'6','0','fixture rule',
            self.now.isoformat(),category='etf' if kind=='fund_flow' else 'stock',triggered=active,name=code)
        persist(self.session,[item],self.now-timedelta(seconds=1),notify=notify)
        return item

    def test_journal_overrides_manual_and_closed_position_does_not_resurrect(self):
        self.trade();self.manual()
        self.assertEqual(positions(self.session,self.now.date(),self.now)['positions']['600519']['quantity'],100)
        self.trade(direction='sell',at=(self.now-timedelta(minutes=30)).replace(tzinfo=None))
        self.assertNotIn('600519',positions(self.session,self.now.date(),self.now)['positions'])

    def test_future_trade_cannot_change_current_position(self):
        self.trade();self.trade(direction='sell',at=(self.now+timedelta(hours=1)).replace(tzinfo=None))
        self.assertEqual(positions(self.session,self.now.date(),self.now)['positions']['600519']['quantity'],100)

    def test_watchlist_shares_quantity_scope_and_cleared_manual_does_not_reappear(self):
        from app.models import WatchlistGroup
        from app.routers.watchlist import list_watchlist_groups
        self.stock();self.trade();self.manual()
        group=WatchlistGroup(name='fixture');self.session.add(group);self.session.commit();self.session.refresh(group)
        self.session.add(WatchlistItem(stock_code='600519',group_id=group.id,created_at=datetime(2026,1,1)));self.session.commit()
        with patch('app.routers.watchlist.utc_now',return_value=self.now):
            view=list_watchlist_groups(self.session)
        self.assertEqual(view[0]['stocks'][0]['position']['quantity'],100)
        self.trade(direction='sell',at=(self.now-timedelta(minutes=1)).replace(tzinfo=None))
        with patch('app.routers.watchlist.utc_now',return_value=self.now):
            view=list_watchlist_groups(self.session)
        self.assertIsNone(view[0]['stocks'][0]['position'])

    def test_latest_quote_date_fetches_bounded_rows_for_large_history(self):
        import sqlite3
        from sqlmodel import SQLModel,Session,create_engine
        from app.routers.watchlist import _get_latest_trade_date
        fetched=[]
        class Cursor(sqlite3.Cursor):
            def fetchall(self):
                rows=super().fetchall();fetched.append(len(rows));return rows
            def fetchone(self):
                row=super().fetchone();fetched.append(int(row is not None));return row
            def fetchmany(self,size=None):
                rows=super().fetchmany() if size is None else super().fetchmany(size)
                fetched.append(len(rows));return rows
        class Connection(sqlite3.Connection):
            def cursor(self,*args,**kwargs):return super().cursor(factory=Cursor)
        connection=sqlite3.connect(':memory:',factory=Connection)
        engine=create_engine('sqlite://',creator=lambda:connection)
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine)
        with Session(engine) as session:
            self.assertIsNone(_get_latest_trade_date(session))
        connection.executemany('INSERT INTO stockdailyquote (stock_code,trade_date,updated_at) VALUES (?,?,?)',
            [(f'600{index:03d}','2026-11-18','2026-11-18') for index in range(1000)]
            +[('600519','2026-11-19','2026-11-19')])
        connection.commit();fetched.clear()
        with Session(engine) as session:
            self.assertEqual(_get_latest_trade_date(session),self.now.date())
        self.assertLessEqual(sum(fetched),1,'Finding the latest date must not materialize historical quote rows')

    def test_historical_positions_use_shanghai_cutoff_and_exclude_manual(self):
        day=self.now.date()-timedelta(days=1)
        self.trade(at=datetime.combine(day,datetime.min.time()))
        self.trade(direction='sell',at=datetime.combine(day,datetime.min.time())+timedelta(hours=17))
        self.manual('000001')
        view=positions(self.session,day,self.now)
        self.assertIn('600519',view['positions'])
        self.assertNotIn('000001',view['positions']);self.assertEqual(view['excluded_manual'],1)
        self.assertGreater(view['late_entries'],0)

    def test_oversold_or_invalid_ledger_is_unknown_and_cannot_fall_back_to_manual(self):
        self.trade(direction='sell');self.trade(quantity=200);self.manual()
        view=positions(self.session,self.now.date(),self.now)
        self.assertEqual(view['invalid_codes'],['600519']);self.assertFalse(view['positions'])

    def test_holdings_are_default_with_explicit_opt_out_and_no_duplicates(self):
        for code in ('600519','000001','000002'):self.stock(code)
        self.trade()
        self.session.add(WatchlistItem(stock_code='600519',created_at=datetime(2026,1,1)))
        self.session.add(WatchlistItem(stock_code='000002',created_at=datetime(2026,1,1)))
        self.session.add(ReviewObservation(stock_code='000001',observation_date=self.now.date(),deadline=self.now.date(),reason='reason',criterion='criterion'))
        self.session.commit()
        excluded=pool(self.session,self.now.date(),ShortTermSettings(include_holdings=False),self.now)[0]
        self.assertEqual(excluded,['000001','000002','600519'])
        enabled=monitoring_scope(self.session,self.now.date(),ShortTermSettings(),self.now)
        self.assertEqual(enabled['codes'],['600519','000001','000002'])
        self.assertEqual(enabled['holdings']['600519']['source'],'journal')

    def test_holdings_expand_actual_quota_batches_and_limit_remains_enforced(self):
        for index in range(51):
            code=f'600{index:03d}';self.stock(code);self.trade(code)
        save_settings(ShortTermSettings(include_holdings=True,max_stocks=100))
        view=capability(self.session,self.store,self.now)
        self.assertEqual(view['batch_calls'],2);self.assertEqual(view['required_hourly_calls'],120)
        self.assertEqual(view['hourly_limit'],10);self.assertFalse(view['continuous_rules_available'])

    def test_holding_flag_patch_preserves_thresholds_and_legacy_client_preserves_flag(self):
        save_settings(ShortTermSettings(daily_move_pct='7',include_holdings=True))
        self.assertTrue(save_settings(ShortTermSettings(daily_move_pct='8'))['include_holdings'])
        result=save_holding_scope(HoldingScopeInput(include_holdings=False))
        self.assertFalse(result['include_holdings']);self.assertEqual(result['daily_move_pct'],'8')
        with self.assertRaises(ValidationError):HoldingScopeInput(include_holdings='true')

    def test_holding_snapshot_remains_immutable_after_position_changes(self):
        self.stock();self.trade()
        scope=monitoring_scope(self.session,self.now.date(),ShortTermSettings(include_holdings=True),self.now)
        item=candidate(self.now.date(),'intraday','move_5m','600519','fixture',1,'3','0','rule',self.now.isoformat())
        attach_holding_scope([item],scope);persist(self.session,[item],self.now-timedelta(seconds=1))
        self.trade(direction='sell',at=(self.now-timedelta(minutes=1)).replace(tzinfo=None))
        view=self.notification_service().get(self.session,state='all')
        self.assertEqual(view['items'][0]['event']['snapshot']['holding']['quantity'],100)
        self.assertIsNone(view['items'][0]['holding'])

    def test_each_source_is_counted_once_and_original_states_are_shared(self):
        self.signal();self.signal('seat_flow_day');self.signal('fund_flow')
        view=self.notification_service().get(self.session)
        self.assertEqual(view['counts']['unread'],3)
        self.assertEqual(view['counts']['sources'],{'review':0,'short_term':1,'monitor':0,'seat':1,'etf':1,'revision':0,'value':0,'strategy':0})
        event=view['items'][0]['event']
        change_state(event['id'],StateInput(date=self.now.date(),action='read'),self.session)
        updated=self.notification_service().get(self.session)
        self.assertEqual(updated['counts']['unread'],2)
        row=next(item for item in self.notification_service().get(self.session,state='processed')['items'] if item['event']['id']==event['id'])
        self.assertEqual(row['state'],'read')

    def test_old_read_does_not_suppress_upgraded_event_or_new_cycle(self):
        self.signal()
        old=self.notification_service().get(self.session)['items'][0]['event']
        change_state(old['id'],StateInput(date=self.now.date(),action='read'),self.session)
        self.signal(level=2)
        view=self.notification_service().get(self.session)
        self.assertEqual(view['counts']['unread'],1);self.assertEqual(view['items'][0]['priority'],2)
        self.assertEqual(view['counts']['total'],1)

    def test_resolved_backfilled_cooled_future_and_outside_window_not_unread(self):
        self.signal('resolved',active=True);self.signal('resolved',active=False)
        self.signal('historical',notify=False)
        self.signal('future',day=self.now.date()+timedelta(days=1))
        self.signal('old',day=self.now.date()-timedelta(days=30))
        self.signal('cooled')
        from app.models import ShortTermEvent
        row=self.session.exec(select(ShortTermEvent).where(ShortTermEvent.kind=='cooled')).first()
        row.notify_after=(self.now+timedelta(minutes=5)).replace(tzinfo=None);self.session.add(row);self.session.commit()
        view=self.notification_service().get(self.session)
        self.assertEqual(view['counts']['unread'],0);self.assertEqual(view['counts']['total'],2)

    def test_future_read_state_cannot_hide_historical_notification(self):
        self.signal();event=self.notification_service().get(self.session)['items'][0]['event']
        self.session.add(ShortTermEventState(event_key=event['key'],cycle=event['cycle'],level=1,action='read',effective_date=self.now.date()+timedelta(days=1)));self.session.commit()
        self.assertEqual(self.notification_service().get(self.session)['counts']['unread'],1)

    def test_filters_pagination_holdings_order_and_evidence_links(self):
        self.stock();self.trade()
        for code in ('000001','000002','600519'):self.signal(code=code)
        service=self.notification_service();view=service.get(self.session,page_size=1)
        self.assertEqual(view['items'][0]['code'],'600519');self.assertEqual(view['pages'],3)
        held=service.get(self.session,holdings_only=True,page=99)
        self.assertEqual(held['total'],1);self.assertEqual(held['page'],1)
        self.signal('seat_flow_day');self.signal('fund_flow')
        seat=service.get(self.session,source='seat')['items'][0]
        fund=service.get(self.session,source='etf')['items'][0]
        self.assertEqual(seat['evidence_link']['query']['tab'],'dragon-tiger')
        self.assertEqual(fund['evidence_link']['path'],'/etfs')
        self.assertEqual(view['items'][0]['link']['query']['event'],str(view['items'][0]['event']['id']))

    def test_real_review_reminders_reuse_acknowledgement_and_snooze(self):
        self.stock();self.trade()
        self.session.add(ReviewObservation(stock_code='600519',observation_date=self.now.date(),deadline=self.now.date(),reason='reason',criterion='criterion'));self.session.commit()
        service=self.notification_service(real=True);before=service.get(self.session)
        self.assertGreater(before['counts']['sources']['review'],0)
        reminder=before['items'][0]['review']
        self.session.add(ReviewReminderState(reminder_key=reminder['key'],effective_date=self.now.date(),snooze_until=None));self.session.commit()
        after=service.get(self.session)
        self.assertEqual(after['counts']['unread'],before['counts']['unread']-1)
        self.assertTrue(all(item['holding'] for item in after['items']))
        self.assertTrue(any(item['state']=='read' for item in service.get(self.session,state='processed')['items']))

    def test_exact_event_link_keeps_saved_version_and_rejects_wrong_day(self):
        from fastapi import HTTPException
        self.signal();old=self.notification_service().get(self.session)['items'][0]['event']
        self.signal(level=2)
        result=saved_event(old['id'],self.now.date(),self.session)
        self.assertFalse(result['is_latest']);self.assertEqual(result['event']['level'],1)
        with self.assertRaises(HTTPException):saved_event(old['id'],self.now.date()-timedelta(days=1),self.session)

    def test_reads_never_call_ai_or_market_source_or_write_states(self):
        self.signal();self.stock();self.trade()
        with patch('app.services.tushare_client.requests.post') as network:
            self.notification_service(real=True).get(self.session)
        network.assert_not_called()
        self.assertFalse(self.session.exec(select(ShortTermEventState)).all())
        self.assertFalse(list(self.store.directory.glob('minute-budget*')))
        with self.assertRaises(ValueError):self.notification_service().get(self.session,self.now.date()+timedelta(days=1))


if __name__=='__main__':unittest.main()

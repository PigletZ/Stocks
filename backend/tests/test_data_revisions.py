import json,os,tempfile,unittest
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import Mock,patch
import pandas as pd
from sqlalchemy import text
from sqlmodel import SQLModel,Session,create_engine,select

with patch.dict(os.environ,{'AUTH_USERNAME':'validation-user','AUTH_PASSWORD':'validation-only','AUTH_SECRET':'validation-signing-key-'*3}):
    from app.models import DataRevision,StockDailyQuote,Stock,FinIncome,ReviewObservation,ShortTermEvent,EtfDailyQuote
    from app.services import data_revisions as revisions
    from app.services.etf_service import EtfService
    from app.services.etf_cache import EtfFrameCache
    from app.services.etf_sync import sync_quotes


class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        SQLModel.metadata.create_all(self.engine)
        revisions.install_triggers(self.engine)
        self.session=Session(self.engine)
        self.addCleanup(self.engine.dispose);self.addCleanup(self.session.close)
        self.day=date(2026,11,30)
        self.session.add(Stock(code='600519',name='fixture',exchange='SH'))
        self.session.commit()

    def rows(self):return self.session.exec(select(DataRevision).order_by(DataRevision.id)).all()

    def test_first_insert_and_identical_retry_do_not_create_history(self):
        quote=StockDailyQuote(stock_code='600519',trade_date=self.day,close=100)
        self.session.add(quote);self.session.commit()
        quote.updated_at=datetime.utcnow()+timedelta(seconds=1);self.session.add(quote);self.session.commit()
        self.assertEqual(self.rows(),[])

    def test_core_sql_updates_are_audited_and_rollback_removes_both_changes(self):
        self.session.add(StockDailyQuote(stock_code='600519',trade_date=self.day,close=100))
        self.session.commit()
        self.session.execute(text("UPDATE stockdailyquote SET close=110 WHERE stock_code='600519'"))
        self.assertEqual(len(self.rows()),1)
        self.session.rollback()
        self.assertEqual(self.rows(),[])
        self.assertEqual(self.session.exec(select(StockDailyQuote)).one().close,100)
        self.session.execute(text("UPDATE stockdailyquote SET close=105 WHERE stock_code='600519'"));self.session.commit()
        row=self.rows()[0]
        self.assertEqual(row.source,'stock_quotes')
        self.assertEqual(revisions.changes(row),[{'field':'close','label':'收盘价（元）','before':100,'after':105,'kind':'changed'}])

    def test_financial_json_order_and_numeric_format_are_not_revisions_but_extra_fields_are(self):
        row=FinIncome(stock_code='600519',end_date=self.day,data_json='{"report_type":"1","basic_eps":1,"extra":null}')
        self.session.add(row);self.session.commit()
        row.data_json='{"extra":null,"basic_eps":1.0,"report_type":"1"}'
        self.session.add(row);self.session.commit();self.assertEqual(self.rows(),[])
        row.data_json='{"extra":null,"basic_eps":2,"report_type":"1"}'
        self.session.add(row);self.session.commit()
        delta=revisions.changes(self.rows()[0])
        self.assertEqual([r['field'] for r in delta],['basic_eps'])
        self.assertEqual(delta[0]['before'],1)
        self.assertEqual(delta[0]['after'],2)

    def test_missing_and_zero_and_removed_fields_remain_distinct(self):
        row=FinIncome(stock_code='600519',end_date=self.day,data_json='{"extra":null}')
        self.session.add(row);self.session.commit()
        row.data_json='{"extra":0,"added":null}';self.session.add(row);self.session.commit()
        delta={d['field']:d for d in revisions.changes(self.rows()[0])}
        self.assertEqual(delta['extra']['before'],None);self.assertEqual(delta['extra']['after'],0)
        self.assertEqual(delta['added']['kind'],'added')
        row.data_json='{}';self.session.add(row);self.session.commit()
        self.assertEqual({r['kind'] for r in revisions.changes(self.rows()[1])},{'removed'})

    def test_installation_is_additive_idempotent_and_does_not_invent_past(self):
        self.session.add(StockDailyQuote(stock_code='600519',trade_date=self.day,close=100));self.session.commit()
        revisions.install_triggers(self.engine);revisions.install_triggers(self.engine)
        self.assertEqual(self.rows(),[])
        triggers=self.session.execute(text("SELECT count(*) FROM sqlite_master WHERE type='trigger' AND name LIKE 'audit_revision_%'" )).scalar()
        self.assertEqual(triggers,10)

    def test_historical_queries_use_discovery_time_and_do_not_reveal_later_related_records(self):
        self.session.add(DataRevision(source='stock_quotes',subject='600519',business_date=self.day,
            before_json='{"close":1}',after_json='{"close":2}',captured_at=datetime(2026,12,2,1)))
        self.session.add(DataRevision(source='stock_quotes',subject='600519',business_date=self.day,
            before_json='{"close":2}',after_json='{"close":3}',captured_at=datetime(2026,12,1,1)))
        self.session.add(ReviewObservation(stock_code='600519',observation_date=self.day,deadline=date(2026,12,10),reason='original',criterion='verify',created_at=datetime(2026,11,30)))
        self.session.add(ReviewObservation(stock_code='600519',observation_date=date(2026,11,29),deadline=date(2026,12,10),reason='late',criterion='verify',created_at=datetime(2026,12,2)))
        self.session.commit()
        listing=revisions.listing(self.session,date(2026,12,1))
        self.assertEqual(listing['total'],1)
        row=self.session.get(DataRevision,listing['items'][0]['id'])
        detail=revisions.detail(self.session,row,date(2026,12,1))
        self.assertEqual([r['reason'] for r in detail['related']['observations']],['original'])
        self.assertEqual(revisions.listing(self.session,date(2026,11,30))['total'],0)
        self.assertEqual(revisions.listing(self.session,date(2026,12,2),source='financial_income')['total'],0)


class EtfBackgroundTests(unittest.TestCase):
    rows=RevisionTests.rows
    def setUp(self):
        RevisionTests.setUp(self)
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        self.etf=EtfService(cache_dir=directory.name)
        self.pro=Mock();self.etf._tushare_pro=self.pro
        self.dates=[d.date() for d in pd.bdate_range('2026-10-01','2026-11-30')]
        self.etf._fetch_trade_dates=Mock(return_value=self.dates)
        self.etf._fetch_etf_basic_list=Mock(return_value=pd.DataFrame())
        self.pro.fund_daily.side_effect=lambda **kw:self.frame(kw['trade_date'])

    @staticmethod
    def frame(day,close=1):
        return pd.DataFrame([{'ts_code':'510300.SH','trade_date':day,'close':close,'pct_chg':0,'amount':10000}])

    def test_background_populates_window_endpoints_without_page_visits_and_logs_only_later_changes(self):
        sync_quotes(self.session,self.dates[-1],service=self.etf)
        last=self.dates[-1]
        saved={r.trade_date for r in self.session.exec(select(EtfDailyQuote)).all()}
        self.assertTrue({last,self.dates[-3],self.dates[-6],self.dates[-11],self.dates[-21]}.issubset(saved))
        self.assertEqual(self.rows(),[])
        self.pro.fund_daily.side_effect=lambda **kw:self.frame(kw['trade_date'],2 if kw['trade_date']==str(last).replace('-','') else 1)
        sync_quotes(self.session,last,service=self.etf)
        rows=self.rows();self.assertEqual(len(rows),1)
        self.assertEqual(rows[0].source,'etf_quotes')
        self.assertEqual([r['field'] for r in revisions.changes(rows[0])],['close'])

    def test_empty_failure_and_invalid_prices_do_not_replace_previous_cache(self):
        day=self.dates[-1];self.etf._fetch_etf_daily_for_date(day)
        original=self.etf._frame_cache.get('daily-'+day.strftime('%Y%m%d'))
        self.pro.fund_daily.side_effect=None
        for frame in (pd.DataFrame(),self.frame(day.strftime('%Y%m%d'),-1),self.frame('20261127'),pd.concat([self.frame(day.strftime('%Y%m%d'))]*2)):
            self.pro.fund_daily.return_value=frame
            result=self.etf._fetch_etf_daily_for_date(day,force=True)
            self.assertEqual(result.iloc[0]['close'],1)
            self.assertEqual(self.etf._frame_cache.get('daily-'+day.strftime('%Y%m%d'))[0],original[0])

    def test_existing_reader_observes_another_process_cache_update(self):
        cache=self.etf._frame_cache;key='daily-20261130'
        cache.put(key,self.frame('20261130',1));self.assertEqual(cache.get(key)[1].iloc[0]['close'],1)
        EtfFrameCache(cache.directory).put(key,self.frame('20261130',2))
        self.assertEqual(cache.get(key)[1].iloc[0]['close'],2)

    def test_partial_new_quote_day_is_rejected_against_known_etf_pool(self):
        self.etf._frame_cache.put('basic',pd.DataFrame([{'code':str(510300+i),'list_date':'20200101'} for i in range(30)]))
        with self.assertRaises(RuntimeError):self.etf._fetch_etf_daily_for_date(self.dates[-1])
        self.assertIsNone(self.etf._frame_cache.get('daily-20261130'))

    def test_unrelated_otc_fund_does_not_block_valid_exchange_quotes(self):
        frame=self.frame('20261130')
        otc=self.frame('20261130');otc['ts_code']='158008.OF'
        self.pro.fund_daily.side_effect=None;self.pro.fund_daily.return_value=pd.concat([frame,otc],ignore_index=True)
        result=self.etf._fetch_etf_daily_for_date(date(2026,11,30))
        self.assertEqual(result['code'].tolist(),['510300'])
        bad=frame.copy();bad['ts_code']='invalid';self.pro.fund_daily.return_value=bad
        with self.assertRaises(RuntimeError):self.etf._fetch_etf_daily_for_date(date(2026,11,27))

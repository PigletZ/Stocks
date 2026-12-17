import json
import os
import unittest
from datetime import datetime, date, timedelta, timezone
from unittest.mock import patch
from types import SimpleNamespace as NS

from fastapi import HTTPException
from sqlmodel import Session, SQLModel, create_engine, select

with patch.dict(os.environ, dict(AUTH_USERNAME='test', AUTH_PASSWORD='fixture-only',
                                 AUTH_SECRET='local-fixture-only-' * 3)):
    from app.models import (Bar, Stock, StockDailyQuote as Quote, IndexDaily, TradeJournal,
        FinIncome, FinCashflow, RiskSubscription, ShortTermEvent, DecisionPlan, StrategyShortSnapshot)
    from app.services import decision_review as desk, risk_push as push, strategy_health, holding_risk, short_term
    from app.services.strategy_index_confirmation import review_indices, INDEX_RULES
    from app.services.strategy_discovery import archived_page
    from app.services.strategy_short_archive import archive_short_list, archive_outcomes
    from app.services.etf_service import EtfService
    from app.routers.bars import get_bars
    from app.services.daily_volume import daily_volume
    from app.services.holding_scope import utc

NOW = datetime(2026, 12, 16, 6)
DAY = NOW.date()
CODE = '600123'


def calendar(start, end):
    return [start + timedelta(days=n) for n in range((end-start).days+1)], NOW


def trade(stamp, qty=100):
    return TradeJournal(stock_code=CODE, direction='buy', price=11, quantity=qty, traded_at=stamp)


class DecisionTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        SQLModel.metadata.create_all(engine)
        self.addCleanup(engine.dispose)
        self.s = Session(engine)
        self.addCleanup(self.s.close)
        self.s.add(Stock(code=CODE, name='示例', industry='制造', exchange='SH'))
        self.s.commit()
        self.body = desk.PlanInput(code=CODE, previous=0, until=DAY, thesis='理由', trigger='突破',
            invalidation='回落', ceiling=10, floor=9, max_weight=20, max_shares=150)

    def test_replay_uses_only_original_plans_and_keeps_versions(self):
        first = desk.save_plan(self.s, self.body, NOW)['id']
        with self.assertRaises(HTTPException) as stale:
            desk.save_plan(self.s, self.body, NOW)
        self.assertEqual(stale.exception.status_code, 409)
        self.s.add(trade(NOW-timedelta(hours=1)))
        self.s.add(trade(NOW+timedelta(minutes=4)))
        self.s.commit()
        later = NOW+timedelta(minutes=15)
        second = desk.save_plan(self.s, self.body.model_copy(update={'previous': first, 'ceiling': 12}), later)['id']
        desk.save_plan(self.s, NS(code=CODE, previous=second), later, retire=True)
        self.assertEqual(len(desk.plans(self.s, later)), 3)
        with patch.object(EtfService,'cached_trade_dates',side_effect=calendar):
            result = desk.execution_summary(self.s, later)
        buy, old = result['items']
        self.assertEqual(buy['plan'], first)
        self.assertEqual(buy['basis']['ceiling'], 10)
        self.assertEqual((buy['held'], buy['price'], buy['quantity']), (200, 11, 100))
        self.assertIsNone(old['basis'])
        self.assertIn('超过股数上限', buy['flags'])
        self.assertIn('超过买入价上限', buy['flags'])
        self.assertTrue(buy['gaps'])
        self.assertEqual(old['flags'], ['无事前计划'])
        self.assertEqual(len(self.s.exec(select(TradeJournal)).all()), 2)

    def test_text_only_and_expired_plans_do_not_count_as_compliant(self):
        plan = self.body.model_copy(update=dict(floor=None, ceiling=None, max_shares=None, max_weight=None))
        desk.save_plan(self.s, plan, NOW)
        self.s.add_all([trade(NOW), trade(NOW+timedelta(minutes=1)), trade(NOW+timedelta(days=1))])
        self.s.commit()
        with patch.object(EtfService, 'cached_trade_dates', side_effect=calendar):
            report = desk.execution_summary(self.s, NOW+timedelta(days=1, minutes=1))
        expired, text, simultaneous = report['items']
        self.assertEqual(expired['flags'], ['计划已到期'])
        self.assertTrue(text['gaps'])
        self.assertEqual(simultaneous['flags'], ['无事前计划'])
        self.assertEqual([group['total'] for group in report['groups']], [1, 1, 0, 1])

    def test_breach_is_versioned_and_must_be_recorded_before_the_buy(self):
        first = desk.save_plan(self.s, self.body, NOW)['id']
        def observe(minute, price, delay=0):
            stamp = NOW+timedelta(minutes=minute)
            checks = holding_risk.plan_floor(self.s, CODE, '示例', DAY, 'intraday', stamp, price)
            return short_term.persist(self.s, checks, utc(stamp)+timedelta(minutes=delay))
        self.assertEqual(observe(1, 8, 2), 1)
        self.s.add_all([trade(NOW+timedelta(minutes=i)) for i in (2, 4, 6)])
        self.s.commit()
        second = desk.save_plan(self.s, self.body.model_copy(update={'previous': first}), NOW+timedelta(minutes=5))['id']
        self.assertEqual(observe(7, 8), 1)
        self.assertEqual(observe(8, 8), 0)
        self.assertEqual(observe(9, 10), 1)
        self.assertEqual(observe(1, 8), 0)
        later = NOW+timedelta(minutes=11)
        with patch.object(EtfService, 'cached_trade_dates', side_effect=calendar):
            new, breached, early = desk.execution_summary(self.s, later)['items']
            item = desk.cockpit(self.s, later)['items'][0]
        self.assertEqual(new['plan'], second)
        self.assertIsNone(early['sample_hit'])
        self.assertIsNone(new['sample_hit'])
        self.assertEqual(breached['sample_hit']['price'], 8)
        self.assertEqual(item['sample_hit']['time'], utc(NOW+timedelta(minutes=7)).isoformat())

    def test_first_close_not_retroactive_or_from_fill_day(self):
        plan = self.body.model_copy(update={'until':DAY+timedelta(days=4)})
        desk.save_plan(self.s, plan, NOW+timedelta(hours=1))
        for offset in (2, 1, 0):
            self.s.add(Quote(stock_code=CODE, trade_date=DAY+timedelta(days=offset), close=8+offset/10))
        self.s.add_all([trade(NOW+timedelta(days=i)) for i in (1, 3)])
        self.s.commit()
        with patch.object(EtfService, 'cached_trade_dates', side_effect=calendar):
            late, early = desk.execution_summary(self.s, NOW+timedelta(days=3, minutes=1))['items']
        self.assertEqual(late['close_hit'], dict(day=str(DAY+timedelta(days=1)), price=8.1))
        self.assertIsNone(early['close_hit'])

    def test_stale_or_simultaneous_quote_and_weight_do_not_trigger(self):
        desk.save_plan(self.s, self.body, NOW)
        row = dict(code=CODE, name='示例', quantity=100, estimate=None, weight=50, state='缺少最近样本',
            sample_time=utc(NOW+timedelta(minutes=1)).isoformat(), price=8, closed=None, close=None)
        board = dict(count=1, date=str(DAY), snapshot_date=str(DAY), last_complete=str(DAY),
            items=[row], invalid=[], unmatched=[], enabled=True, period=30, include_holdings=True, captured_time='14:00')
        with patch.object(desk.holding_dashboard, 'dashboard', return_value=board):
            desk.cockpit(self.s, NOW+timedelta(minutes=20))
            self.assertEqual(row['deviations'], [])
            self.assertEqual(len(row['gaps']), 2)
            row.update(state='已取得样本', sample_time=utc(NOW).isoformat())
            desk.cockpit(self.s, NOW+timedelta(minutes=20))
            self.assertIsNone(row['quote'])
            row.update(sample_time=utc(NOW+timedelta(minutes=1)).isoformat())
            board['captured_time'] = '14:01'
            desk.cockpit(self.s, NOW+timedelta(minutes=20))
            self.assertEqual(row['deviations'], ['触及失效价','超过仓位上限'])
            row.update(closed=str(DAY), expected_close=str(DAY), close=12)
            desk.cockpit(self.s, NOW+timedelta(hours=2))
            self.assertEqual(row['quote']['source'], '收盘')
            self.assertEqual(row['deviations'], ['超过仓位上限'])

    def test_expired_push_on_plan_revision_or_retirement_is_skipped(self):
        first = desk.save_plan(self.s, self.body, NOW)['id']
        self.s.add(RiskSubscription(fingerprint='local', endpoint='https://web.push.apple.com/'+'a'*32,
                                    created_at=NOW-timedelta(minutes=1)))
        self.s.commit()
        def hit(minute):
            stamp = NOW+timedelta(minutes=minute)
            short_term.persist(self.s, holding_risk.plan_floor(self.s, CODE, '示例', DAY, 'intraday', stamp, 8), utc(stamp))
        hit(1)
        second = desk.save_plan(self.s, self.body.model_copy(update={'previous':first}), NOW+timedelta(minutes=2))['id']
        with patch.object(push, 'signing_key', return_value=None):
            run = lambda n: push.dispatch(self.s, utc(NOW+timedelta(minutes=n)), lambda *a:201)
            self.assertEqual(run(3), 0)
            hit(4)
            self.assertEqual(run(5), 0)  # respect the 15 minute cooldown
            self.assertEqual(run(17), 1)
            stamp = NOW+timedelta(minutes=18)
            short_term.persist(self.s, holding_risk.plan_floor(self.s, CODE, '示例', DAY, 'intraday', stamp, 10), utc(stamp))
            hit(19)
            desk.save_plan(self.s, NS(code=CODE, previous=second), NOW+timedelta(minutes=20), retire=True)
            self.assertEqual(run(35), 0)

    def test_invalid_threshold_and_expired_date(self):
        for changes in ({'until': DAY-timedelta(days=1)}, {'floor': 11}):
            with self.assertRaises(HTTPException):
                desk.save_plan(self.s, self.body.model_copy(update=changes), NOW)
        self.assertFalse(self.s.exec(select(DecisionPlan)).all())

    def test_floor_is_not_retroactive(self):
        desk.save_plan(self.s, self.body, NOW)
        check = lambda stamp, price: holding_risk.plan_floor(self.s,CODE,'示例',DAY,'intraday',stamp,price)
        self.assertEqual(check(NOW,8),[])
        self.assertTrue(check(NOW+timedelta(minutes=1),9)[0]['active'])
        self.assertFalse(check(NOW+timedelta(minutes=1),10)[0]['active'])
        self.assertEqual(check(NOW+timedelta(minutes=1),None),[])

    def test_summary_and_stale_exposure(self):
        desk.save_plan(self.s, self.body, NOW)
        self.s.add(trade(NOW+timedelta(minutes=1)))
        self.s.add(Quote(stock_code=CODE, trade_date=DAY, close=8, amount=80000))
        self.s.commit()
        later = NOW+timedelta(hours=2)
        with patch.object(EtfService,'cached_trade_dates',side_effect=calendar):
            summary = desk.briefing(self.s, DAY, later)
            board = desk.cockpit(self.s, later)
        self.assertEqual(summary['trades'][0]['flags'], ['超过买入价上限'])
        self.assertEqual(summary['trades'][0]['id'], self.s.exec(select(TradeJournal.id)).one())
        self.assertEqual(summary['trades'][0]['traded_at'], utc(NOW+timedelta(minutes=1)).isoformat())
        self.assertIsNone(summary['account'])
        self.assertIn('触及失效价',summary['follow'][0]['reasons'])
        self.assertFalse(board['exposure']['scenarios'])
        self.assertTrue(board['items'][0]['deviations'])
        item = dict(code=CODE, weight=80, name='示例', estimate=None)
        mock = dict(count=1, date=str(DAY), snapshot_date=str(DAY), last_complete=str(DAY),
                    items=[item], invalid=[], unmatched=[])
        risk = desk.exposure(self.s, mock)
        self.assertEqual(risk['scenarios'][2]['impact'], -8)
        self.assertEqual(risk['industry_weight'], 80)
        self.assertFalse(desk.exposure(self.s, {**mock,'unmatched':['600001']})['scenarios'])

    def test_financial_uses_published_matching_period_only(self):
        period = date(2026,9,30)
        self.s.add(FinIncome(stock_code=CODE, end_date=period, f_ann_date=DAY, n_income_attr_p=-1))
        self.s.add(FinCashflow(stock_code=CODE, end_date=period, f_ann_date=DAY+timedelta(days=1), n_cashflow_act=10))
        self.s.commit()
        data = desk.fundamentals(self.s, CODE, DAY)
        self.assertTrue(data['negative'])
        self.assertFalse(data['positive'])
        self.assertEqual(len(data['events']),1)

    def test_daily_volume_cross_check_read_does_not_rewrite(self):
        bar = Bar(stock_code=CODE,timestamp=NOW,interval='1d',open=10,close=10,low=9,high=11,volume=80)
        q = Quote(stock_code=CODE, trade_date=DAY, close=10, amount=80000)
        self.s.add_all([bar,q])
        self.s.commit()
        data = get_bars(CODE, auto_sync=False, session=self.s)
        self.assertEqual((data[0].volume,data[0].volume_basis),(8000,'converted'))
        self.assertEqual(bar.volume,80)
        self.assertFalse(self.s.dirty)
        q.amount=800
        self.assertEqual(daily_volume(bar,q),(80,'shares'))
        q.amount=8000
        self.assertEqual(daily_volume(bar,q),(80,'unknown'))
        self.assertEqual(daily_volume(bar,None),(80,'unknown'))

    def test_archive_retry_and_enrichment_never_rewrite(self):
        row = dict(code=CODE,rank=1,daily_change_pct=4,peer_evidence=[],index_confirmation={
            'code':'000001','date':str(DAY),'status':'unknown','valid_days':5,'required_days':6})
        data = dict(date=str(DAY), items=[row], index_rules=INDEX_RULES, rule_version=1,
                    status='ready', coverage=dict(universe=1,quoted=1,liquid=1,evaluated=1))
        with patch('app.services.strategy_short_archive.discover', return_value=data):
            self.assertFalse(archive_short_list.__wrapped__(self.s, NOW+timedelta(hours=3,minutes=30),calendar))
        self.assertIsNone(self.s.get(StrategyShortSnapshot, DAY))
        for i in range(-1,6):
            price = 400 if i<0 else 101 if i==0 else 100
            self.s.add(IndexDaily(code='000001',name='示例',trade_date=DAY-timedelta(days=i),close=price,
                       open=100,high=price,low=100,volume=20,amount=3000,change=0,change_pct=1))
        record = StrategyShortSnapshot(trade_date=DAY, payload_json=json.dumps(data))
        self.s.add(record)
        self.s.commit()
        page = archived_page(self.s,record,1,calendar)
        self.assertEqual(page['items'][0]['index_confirmation']['status'],'aligned')
        self.assertTrue(page['items'][0]['index_confirmation']['rechecked'])
        self.assertEqual(json.loads(record.payload_json),data)
        report=archive_outcomes(self.s,DAY,NOW+timedelta(hours=4),calendar)
        self.assertEqual(report['rechecked']['aligned']['total'],1)
        self.assertEqual(report['groups']['index_unknown']['total'],1)
        self.assertEqual(report['groups']['index_aligned']['total'],0)
        review_indices(self.s,DAY,[row],lambda a,b:None,INDEX_RULES)
        self.assertEqual(row['index_confirmation']['status'],'unknown')

    def test_rolling_gap_and_drawdown(self):
        data = [dict(daily=dict(equity=n),benchmark=dict(equity=1)) for n in (1,1.2,1.1,.9)]
        result = strategy_health.window_stats(data,3)
        self.assertEqual((result['streak'],result['excess'],result['drawdown']),(2,-10,-25))
        self.assertEqual(strategy_health.window_stats(data,20)['state'],'short')
        data[2]=None
        self.assertEqual(strategy_health.window_stats(data,3)['state'],'gap')

    def test_push_rejects_unknown_hosts_and_insecure_urls(self):
        for bad in ['http://fcm.googleapis.com/'+'a'*22, 'https://web.push.apple.com.other/'+'a'*22,
                    'https://example.org/a', 'https://web.push.apple.com@host.example/'+'a'*20]:
            with self.assertRaises(HTTPException):
                push.check_endpoint(bad)

    def test_payload_free_signed_push_never_follows_redirects(self):
        import base64
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        key=ec.generate_private_key(ec.SECP256R1())
        endpoint='https://web.push.apple.com/'+'a'*32
        with patch.object(push.requests, 'post') as post:
            post.return_value.__enter__.return_value.status_code=201
            self.assertEqual(push.send(endpoint,utc(NOW),key),201)
        args=post.call_args.kwargs
        self.assertFalse(args['allow_redirects'])
        self.assertEqual(args['data'], b'')
        token=args['headers']['Authorization'].split('t=')[1].split(',')[0]
        signed, sig=token.rsplit('.',1)
        sig=base64.urlsafe_b64decode(sig+'==')
        key.public_key().verify(encode_dss_signature(int.from_bytes(sig[:32],'big'),
            int.from_bytes(sig[32:],'big')),signed.encode(),ec.ECDSA(hashes.SHA256()))

    def test_full_market_ingest_stores_shares(self):
        import pandas as pd
        from app.services.tushare_stock_service import TushareStockService
        df=pd.DataFrame([dict(ts_code='600123.SH',open=10,close=10,high=10,low=10,vol=80,amount=80)])
        api=TushareStockService()
        with patch.object(api,'_get_tushare_pro'), patch.object(api,'_fetch_all_pages',side_effect=[df,pd.DataFrame()]):
            quotes, bars=api.fetch_daily_snapshot(DAY)
        self.assertEqual(bars[0].volume,8000)
        self.assertEqual(daily_volume(bars[0],quotes[0]),(8000,'shares'))

    def test_daily_comparison_excludes_rank_published_after_open(self):
        previous=DAY-timedelta(days=1)
        data=json.dumps({'items':[dict(code=CODE,name='示例')]})
        archive=StrategyShortSnapshot(trade_date=previous,captured_at=NOW,payload_json=data)
        self.s.add(archive)
        self.s.add(Quote(stock_code=CODE,trade_date=DAY,change_pct=2.5))
        self.s.commit()
        self.assertIsNone(desk.previous_ranking(self.s,previous,DAY))
        archive.captured_at=NOW-timedelta(days=1)
        self.s.commit()
        self.assertEqual(desk.previous_ranking(self.s,previous,DAY)[0]['move'],2.5)

    def test_push_merges_deduplicates_and_recovers_without_sending_data(self):
        endpoint='https://web.push.apple.com/'+'a'*32
        item=RiskSubscription(fingerprint='local', endpoint=endpoint, created_at=NOW-timedelta(hours=1))
        self.s.add(item)
        def add(code,active=True,level=1):
            self.s.add(ShortTermEvent(event_key=code,subject=code,business_date=DAY,mode='intraday',category='stock',
                kind='risk_support',title='private',level=level,active=active,snapshot_json='{}',
                notify_after=NOW,detected_at=NOW))
            self.s.commit()
        add('a')
        add('b')
        calls=[]
        def run(status=201):
            with patch.object(push,'signing_key',return_value=None):
                return push.dispatch(self.s,utc(NOW),lambda url,stamp,key:calls.append(url) or status)
        self.assertEqual(run(),1)
        self.assertEqual(run(),0)
        add('a',level=2)
        self.assertEqual(run(),1)
        add('a',False)
        self.assertEqual(run(),1)
        self.assertEqual(calls,[endpoint]*3)
        add('b',False)
        run(410)
        self.assertFalse(self.s.exec(select(RiskSubscription)).all())

import json
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

with patch.dict(os.environ, {'AUTH_USERNAME':'test-user', 'AUTH_PASSWORD':'test-password-only',
                              'AUTH_SECRET':'test-signing-key-only-'*3}):
    from sqlmodel import SQLModel, Session, create_engine, select
    from app.models import (Holding, HoldingReconciliationSnapshot, MarketDailyStat, LimitUpDaily, StockDailyQuote, Stock,
                            ReviewObservation, ReviewStrategySource, ReviewVerification, StrategyShortSnapshot,
                            StrategyValueSnapshot, TradeJournal)
    from app.services.review_workbench import ReviewWorkbench
    from app.services.review_service import ReviewService
    from app.services.journal_service import JournalService
    from app.routers.journal import HoldingSnapshotIn, create_holding_snapshot, holding_snapshots
    from app.routers.journal import FillBatch, FillCommit, preview_fills, import_fills
    from app.models import StockAdjustmentFactor
    from app.services.trade_analysis import analyze
    from app.routers.review import create_observation, get_strategy_draft, verify_observation, ObservationIn, VerificationIn
    from fastapi import HTTPException


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        SQLModel.metadata.create_all(self.engine)
        self.session=Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.session.close)
        self.prev,self.day=date(2026,1,5),date(2026,1,6)

    def stat(self, day, count):
        self.session.add(MarketDailyStat(stat_date=day,limit_up=count))
        self.session.commit()

    def limit(self, day, code):
        self.session.add(LimitUpDaily(stock_code=code,name=code,trade_date=day,limit_type='U',limit_times=1,pct_chg=10))
        self.session.commit()

    def test_unknown_quote_is_not_decline_and_flat_is_not_up(self):
        self.stat(self.prev,2);self.stat(self.day,0)
        self.limit(self.prev,'000001');self.limit(self.prev,'000002')
        self.session.add(StockDailyQuote(stock_code='000002',trade_date=self.day,change_pct=0))
        self.session.commit()
        result=ReviewWorkbench().get(self.session,self.day)['performance']
        self.assertEqual({r['code']:r['status'] for r in result['items']},{'000001':'未知','000002':'平盘'})
        self.assertEqual(result['stats']['avg_pct'],0)
        self.assertEqual(result['stats']['quote_samples'],1)
        self.assertEqual(result['stats']['unknown'],1)

    def test_holding_screenshot_saves_a_separate_dated_snapshot_and_reuses_retries(self):
        self.session.add(Stock(code='000001', name='样本甲', exchange='SZ'))
        self.session.add(Stock(code='000002', name='样本乙', exchange='SZ'))
        self.session.add(Holding(stock_code='000002', quantity=300, cost_price=8))
        self.session.add(TradeJournal(stock_code='000001', direction='buy', quantity=1200, price=10,
                                      traded_at=datetime(2026, 1, 5, 3)))
        self.session.add(TradeJournal(stock_code='000001', direction='sell', quantity=200, price=10,
                                      traded_at=datetime(2026, 1, 6, 3)))
        self.session.commit()
        body = HoldingSnapshotIn(date=self.prev, items=[
            {'code':'000001','quantity':1400,'quantity_source':'estimated','market_value':14910,'quote_price':10.65},
            {'code':'000002','quantity':0,'quantity_source':'confirmed','market_value':0},
        ])
        result = create_holding_snapshot(body, self.session)
        self.assertEqual([(item['ledger_quantity'], item['difference']) for item in result['items']], [(1200, 200), (0, 0)])
        body.items.reverse()
        self.assertEqual(create_holding_snapshot(body, self.session)['id'], result['id'])
        self.assertEqual(len(holding_snapshots(self.session)), 1)
        self.assertEqual(len(self.session.exec(select(TradeJournal)).all()), 2)
        body.items[0].code = '000001'
        with self.assertRaises(HTTPException) as duplicate:
            create_holding_snapshot(body, self.session)
        self.assertEqual(duplicate.exception.status_code, 400)
        self.assertEqual(len(self.session.exec(select(HoldingReconciliationSnapshot)).all()), 1)

    def test_snapshot_validates_estimates_manual_overrides_and_scope_before_writing(self):
        self.session.add(Stock(code='000001', name='样本甲', exchange='SZ'))
        self.session.commit()
        row = dict(code='000001', quantity=100, quantity_source='estimated', market_value=1000, quote_price=10)
        for changes, account, complete in [
            ({'quote_price': None}, {}, False), ({'quantity': 10}, {}, False),
            ({'quantity_source': 'confirmed', 'quantity': 10}, {}, False),
            ({'quantity_source': 'confirmed', 'quantity': 0, 'quote_price': None}, {}, False),
            ({}, {'market_value': 1001}, True), ({}, {'market_value': 900}, False),
            ({}, {'total_assets': 500}, False), ({}, {'daily_pnl': 1.005}, False),
        ]:
            with self.assertRaises(HTTPException):
                create_holding_snapshot(HoldingSnapshotIn(date=self.day, items=[{**row, **changes}],
                                        account=account, complete=complete), self.session)
        with self.assertRaises(HTTPException):
            create_holding_snapshot(HoldingSnapshotIn(date=self.day, items=[]), self.session)
        self.assertEqual(holding_snapshots(self.session), [])

    def test_partial_snapshot_does_not_infer_missing_positions_and_strategies_are_dated(self):
        for code in ('000001', '000002', '000003'):
            self.session.add(Stock(code=code, name=code, exchange='SZ'))
        self.session.add(TradeJournal(stock_code='000003', direction='buy', quantity=30, price=10,
                                     traded_at=datetime(2026, 1, 5, 3)))
        self.session.add(StrategyShortSnapshot(trade_date=self.prev, payload_json=json.dumps(
            {'items': [{'code': '000001', 'rank': 5}]})))
        self.session.add(StrategyShortSnapshot(trade_date=self.day, payload_json='{"items":[]}'))
        self.session.add(StrategyValueSnapshot(trade_date=self.day, payload_json=json.dumps({
            'items': [{'code':'000001', 'value_rank':4,'discount':.25}],
            'repair': {'ready': True, 'items':[{'code':'000001', 'status':'started'}]}})))
        self.session.commit()
        def entry(code, qty):
            return dict(code=code, quantity=qty, quantity_source='confirmed', quote_price=10)
        def save(day, rows, complete=False, **account):
            return create_holding_snapshot(HoldingSnapshotIn(date=day, items=rows, complete=complete,
                                           account=account), self.session)
        current = [entry('000001', 100), entry('000003', 20)]
        save(self.day, current)
        first = save(self.prev, [entry('000001', 80), entry('000002', 20)])
        self.assertIsNone(first['items'][0]['signals']['value'])
        partial = save(self.day, current)
        a, b, c = partial['items']
        self.assertEqual(partial['previous_date'], str(self.prev))
        self.assertEqual(a['change'], 20)
        self.assertIsNone(b['change'])
        self.assertIsNone(b['difference'])
        self.assertIsNone(c['change'])
        self.assertEqual(a['previous_signals']['short']['rank'], 5)
        self.assertFalse(a['signals']['short']['listed'])
        self.assertEqual(a['signals']['value']['repair'], 'started')
        self.assertEqual(a['signals']['value']['rank'], 4)
        save(self.prev, [entry('000001', 120), entry('000002', 20)], True)
        account = dict(total_assets=1250, market_value=1200, available_cash=50, daily_pnl=-30, net_transfer=50)
        full = save(self.day, current, True, **account)
        self.assertEqual(full['id'], save(self.day, current, True, **account)['id'])
        self.assertNotEqual(full['id'], partial['id'])
        self.assertEqual([r['change'] for r in full['items']], [-20, -20, 20])
        self.assertEqual(full['items'][0]['weight_pct'], 80)
        self.assertEqual(full['account'], account)
        self.assertEqual(holding_snapshots(self.session)[0]['account'], account)
        empty = save(self.day, [], True, market_value=0)
        self.assertEqual(empty['items'][-1]['difference'], -30)
        self.assertEqual(empty['count'], 0)

    def test_checked_fills_atomic_order_duplicate_and_fee_correction(self):
        self.session.add(Stock(code='000001',name='测试',exchange='SZ'))
        self.session.commit()
        buy = dict(stock_code='000001', price=11, quantity=200, direction='buy', amount=2200,
                   traded_at='2026-01-05T10:00:32+08:00', fee=None)
        sell = dict(buy, direction='sell', traded_at='2026-01-06T09:48:18+08:00', quantity=300, amount=3300)
        with self.assertRaisesRegex(HTTPException, '100 股'):
            preview_fills(FillBatch(items=[sell, buy], allow_pending_fees=True), self.session)
        with self.assertRaisesRegex(HTTPException, '费用'):
            preview_fills(FillBatch(items=[buy]), self.session)
        for changes in ({'amount': 100}, {'stock_code':'600999'}, {'traded_at':'2099-01-01T00:00:00Z'},
                        {'traded_at': '2026-01-01T00:00:00'}):
            with self.assertRaises(HTTPException):
                preview_fills(FillBatch(items=[dict(buy,**changes)],allow_pending_fees=True),self.session)
        self.assertEqual(self.session.exec(select(TradeJournal)).all(), [])
        sell.update(quantity=100,amount=1100,fee=1)
        body = FillBatch(items=[sell, buy, buy], allow_pending_fees=True)
        def submit():
            plan = preview_fills(body, self.session)
            return import_fills(FillCommit(**body.model_dump(), revision=plan['revision']), self.session)
        self.assertEqual(submit(), {'inserted':2,'skipped':[3]})
        self.assertEqual(submit(), {'inserted':0,'skipped':[1,2,3]})
        service = JournalService()
        self.assertEqual(service.get_stats(self.session)['pending_fees'], 1)
        purchase = self.session.exec(select(TradeJournal).order_by(TradeJournal.id)).first()
        self.assertEqual(purchase.traded_at,datetime(2026,1,5,2,0,32))
        service.update_trade(purchase.id,self.session,fee=2)
        self.assertEqual(service.get_stats(self.session)['pending_fees'], 0)
        self.assertEqual(service.get_stats(self.session)['total_realized'], -2)

    def test_trade_analysis_uses_prior_publication_fifo_exact_days_and_adjustment(self):
        code = '000001'
        self.session.add(Stock(code=code,name='测试',exchange='SZ'))
        days = [date(2026,1,n) for n in (5,6,7,8,9,12,13,14,15,16,19,20)]
        for i, day in enumerate(days):
            self.session.add(StockDailyQuote(stock_code=code, trade_date=day, close=9 if i==0 else 12 if i<4 else 6))
            if i != 6:
                self.session.add(StockAdjustmentFactor(stock_code=code, trade_date=day, factor='1' if i<4 else '2'))
        payload = json.dumps({'items':[{'code':code}]})
        self.session.add(StrategyShortSnapshot(trade_date=days[0],captured_at=datetime(2026,1,5,12),payload_json=payload))
        self.session.add(StrategyValueSnapshot(trade_date=days[0],generated_at=datetime(2026,1,6,4),payload_json=payload))
        for n,side,price,qty in [(6,'buy',10,200),(7,'sell',11,100),(8,'sell',9,100)]:
            self.session.add(TradeJournal(stock_code=code,direction=side,price=price,quantity=qty,fee=2,
                                          traded_at=datetime(2026,1,n,2)))
        self.session.commit()
        now = datetime(2026,1,21,12,tzinfo=timezone.utc)
        result = analyze(self.session,now,lambda a,b: ([d for d in days if a<=d<=b],now))
        last,first,buy = result['items']
        self.assertEqual(buy['after'],[20,20,None,20])
        self.assertTrue(buy['short'])
        self.assertIsNone(buy['value'])
        self.assertEqual(result['horizons'][2]['buy']['count'],0)
        self.assertEqual([first['pnl'], last['pnl']], [97,-103])
        group=next(g for g in result['groups'] if g['key']=='short' and g['flag'])
        self.assertEqual(group['net'], {'count':1, 'total':1, 'mean':-0.3, 'positive':0})
        self.assertEqual(result['max_drawdown'],103)
        self.assertEqual(result['max_giveback'],30)
        self.assertEqual(result['holding_groups'][0]['pnl'],-6)
        missing=analyze(self.session,now,lambda a,b: None)
        self.assertEqual(missing['items'][0]['after'],[None]*4)
        self.assertEqual(missing['wins'],1)
        self.assertIsNone(missing['max_giveback'])

    def test_unrounded_inventory_and_broker_gap_are_distinct(self):
        from app.services.trade_fees import valuation
        code = '000001'
        self.session.add(Stock(code=code, name='样本甲', exchange='SZ'))
        self.session.add(StockDailyQuote(stock_code=code, trade_date=self.day, close=10))
        service = JournalService()
        service.create_trade(code, 'buy', 10.01, 300, 5, datetime(2026,1,5,3), None, self.session)
        pos = service.get_positions(self.session)[0]
        self.assertEqual((pos['cost_price'], pos['unrealized_pnl']), (10.027, -8))
        self.assertEqual(valuation(service.get_position_map(self.session)[code], 10)['unrealized_pnl'], -8)
        body = HoldingSnapshotIn(date=self.day, complete=True, account={'total_assets':4000,'market_value':3000},
            items=[dict(code=code, quantity=300, quantity_source='confirmed', quote_price=10,
                        market_value=3000, cost_price=10.027, broker_pnl=-8.03)])
        row = create_holding_snapshot(body, self.session)['items'][0]
        self.assertEqual((row['cost_gap'],row['market_gap'],row['pnl_gap'],row['possible_fee_gap']), (0,0,-.03,.03))
        self.assertEqual(row['scenarios'][0], {'shock':-10,'pnl':-300,'impact':-7.5})
        service.create_trade(code,'sell',11,100,5,datetime(2026,1,6,3),None,self.session)
        row = create_holding_snapshot(body, self.session)['items'][0]
        self.assertEqual(row['market_gap'], 1000)
        self.assertNotIn('possible_fee_gap', row)
        self.assertNotIn('pnl_gap', row)

    def test_fee_states_survive_notes_and_do_not_reprice_history(self):
        from app.services.trade_fees import estimate, Rates
        from app.models import TradeFeeRecord
        rates = Rates()
        self.assertEqual(estimate(10, 1001, 'buy', rates)['commission'],5.01)
        self.assertEqual(estimate(10, 300, 'sell', rates)['total'],6.53)
        journal = JournalService()
        with patch('app.services.trade_fees.profile', return_value=rates):
            trade = journal.create_trade('000001','buy',10,300,5.03,datetime(2026,1,5),None,self.session,'estimated')
        self.assertEqual(journal.get_stats(self.session)['estimated_fees'],1)
        with patch('app.services.trade_fees.profile', return_value=Rates(minimum=6)):
            kept = journal.update_trade(trade['id'],self.session,note='理由')
            self.assertEqual(kept['fee_details']['total'],5.03)
            with self.assertRaises(ValueError):
                journal.update_trade(trade['id'],self.session,fee_mode='estimated',fee=5.03)
            self.session.rollback()
        journal.update_trade(trade['id'],self.session,fee_mode='pending',fee=0)
        journal.update_trade(trade['id'],self.session,note='新理由')
        self.assertEqual(journal.get_stats(self.session)['pending_fees'],1)
        fixed = journal.update_trade(trade['id'],self.session,fee_mode='confirmed',fee=0)
        self.assertEqual((fixed['note'],fixed['fee_mode']),('新理由','confirmed'))
        journal.delete_trade(trade['id'], self.session)
        self.assertEqual(self.session.exec(select(TradeFeeRecord)).all(), [])

    def test_behaviour_uses_only_prior_evidence_and_complete_windows(self):
        from app.services.trade_behaviour import repeat_patterns
        from app.models import HoldingAuditHistory, HoldingSnapshotContext
        days = [date(2026,1,d) for d in [5,6,7,8,9,12,13,14]]
        self.session.add(MarketDailyStat(stat_date=days[0],up=20,down=80))
        self.session.add(HoldingAuditHistory(code='000001', created_at=datetime(2026,1,6,8),reason='当时理由',
            report_json=json.dumps({'model':'test','result':{},'labels':{}})))
        self.session.add(StrategyValueSnapshot(trade_date=days[0],generated_at=datetime(2026,1,5,12),
            payload_json=json.dumps({'items':[], 'repair':{'ready':True,'items':[{'code':'000001','status':'started'}]}})))
        for i, d in enumerate(days):
            self.session.add(StockDailyQuote(stock_code='000001',trade_date=d,close=[10,11,12,9,9,10,11,14][i]))
            self.session.add(StockAdjustmentFactor(stock_code='000001',trade_date=d,factor='1'))
        snap = HoldingReconciliationSnapshot(snapshot_date=days[0],rows_json='[]',fingerprint='test',
                                              created_at=datetime(2026,1,5,10))
        self.session.add(snap)
        self.session.flush()
        self.session.add(HoldingSnapshotContext(snapshot_id=snap.id,complete=True,total_assets=4000))
        for day,hour,side,price,qty in [(5,5,'buy',12,200),(6,1,'sell',10,100),(6,2,'buy',10,100)]:
            self.session.add(TradeJournal(stock_code='000001',direction=side,price=price,quantity=qty,
                                          traded_at=datetime(2026,1,day,hour)))
        self.session.commit()
        now = datetime(2026,1,16,12,tzinfo=timezone.utc)
        result = analyze(self.session,now,lambda a,b: (days,now))
        item = result['items'][0]
        self.assertEqual(item['repair'],'started')
        self.assertEqual([item[k] for k in ('weight','peak','trough','drawdown')],[50,20,-10,25])
        self.assertTrue(all(item[k] for k in ('after_loss','average_down','heavy','weak')))
        self.assertFalse(item['early'])
        self.assertEqual(result['audits'][0]['after'],0)
        self.assertEqual(repeat_patterns(result),[])
        self.assertIsNone(analyze(self.session,now,lambda a,b: None)['items'][0]['peak'])

    def test_incomplete_today_cannot_report_zero_continuation(self):
        self.stat(self.prev,1);self.stat(self.day,1);self.limit(self.prev,'000001')
        result=ReviewWorkbench().get(self.session,self.day)
        self.assertFalse(result['performance']['ready'])
        self.assertIsNone(result['performance']['stats']['promote_rate'])
        self.assertIsNone(result['structure']['highest'])

    def test_history_first_rate_is_independent_of_selected_range(self):
        self.stat(self.prev,2);self.stat(self.day,1)
        self.limit(self.prev,'000001');self.limit(self.prev,'000002');self.limit(self.day,'000001')
        result=ReviewService().get_emotion_series(self.day,self.day,self.session)
        self.assertEqual(result[0]['promote_rate'],50)
        wider=ReviewService().get_emotion_series(self.prev,self.day,self.session)
        self.assertEqual(wider[-1]['promote_rate'],result[0]['promote_rate'])

    def test_strategy_draft_checks_version_and_keeps_original_evidence(self):
        code = '000001'
        candidate = {'code': code, 'name': '观察样本', 'value_rank': 3, 'normalized_pe': 11, 'peer_pe': 16,
                     'discount': .3125, 'cash_coverage': 1.17}
        payload = {'rules': {'version': 1}, 'items': [candidate]}
        archive = StrategyValueSnapshot(trade_date=self.prev, payload_json=json.dumps(payload))
        self.session.add(Stock(code=code, name='观察样本', exchange='SZ'))
        self.session.add(archive)
        self.session.add(StrategyShortSnapshot(trade_date=self.prev, payload_json=json.dumps(
            {'rule_version': 2, 'items': [{'code': code, 'name': '观察样本', 'rank': 4, 'breakout_level': 10}]})))
        self.session.commit()

        short_draft = get_strategy_draft('short', code, self.prev, self.session)
        self.assertEqual(short_draft['deadline_days'], 3)
        self.assertEqual(short_draft['source']['rule_version'], 2)
        initial = get_strategy_draft('value', code, self.prev, self.session)
        self.assertEqual(initial['deadline_days'], 20)
        self.assertEqual(initial['source']['snapshot_version'], 1)
        self.assertIsNone(initial['existing_id'])
        candidate['normalized_pe'] = 12
        archive.payload_json = json.dumps(payload)
        self.session.commit()
        body = ObservationIn(code=code, observation_date=self.prev, reason='用户编辑的理由',
                             criterion=initial['criterion'], deadline=self.day,
                             strategy={'kind': 'value', 'fingerprint': initial['fingerprint']})
        with self.assertRaises(HTTPException) as stale:
            create_observation(body, self.session)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertFalse(self.session.exec(select(ReviewObservation)).all())

        current = get_strategy_draft('value', code, self.prev, self.session)
        body.strategy.fingerprint = current['fingerprint']
        observation = create_observation(body, self.session)
        candidate['normalized_pe'] = 14
        archive.payload_json = json.dumps(payload)
        self.session.commit()
        source = self.session.get(ReviewStrategySource, observation['id'])
        self.assertEqual(json.loads(source.payload_json)['metrics']['normalized_pe'], 12)
        self.assertEqual(self.session.get(ReviewObservation, observation['id']).reason, '用户编辑的理由')
        self.assertEqual(get_strategy_draft('value', code, self.prev, self.session)['existing_id'], observation['id'])

    def test_historical_observation_does_not_read_future_verdict_or_price(self):
        self.session.add(Stock(code='000001',name='Example',exchange='SZ'))
        row=ReviewObservation(stock_code='000001',observation_date=self.prev,reason='original',criterion='test',deadline=self.day)
        self.session.add(row);self.session.commit();self.session.refresh(row)
        self.session.add(ReviewVerification(observation_id=row.id,review_date=self.day,verdict='符合预期',
                                            updated_at=datetime.combine(self.day,datetime.min.time())))
        for d,price in [(self.prev,10),(self.day,20)]:
            self.session.add(StockDailyQuote(stock_code='000001',trade_date=d,close=price))
        self.session.commit()
        old=ReviewWorkbench.observations(self.session,self.prev)[0]
        self.assertEqual(old['verdict'],'待验证')
        self.assertEqual(old['price_change'],0)
        now=ReviewWorkbench.observations(self.session,self.day)[0]
        self.assertEqual(now['price_change'],100)
        self.assertEqual(now['verdict'],'符合预期')

    def test_verification_does_not_overwrite_original_reason(self):
        self.session.add(Stock(code='000001',name='Example',exchange='SZ'));self.session.commit()
        created=create_observation(ObservationIn(code='000001',observation_date=self.prev,
            reason='original',criterion='condition',deadline=self.day),self.session)
        verify_observation(created['id'],VerificationIn(verdict='继续观察',explanation='evidence'),self.day,self.session)
        row=self.session.get(ReviewObservation,created['id'])
        self.assertEqual(row.reason,'original')
        self.assertEqual(row.criterion,'condition')
        with self.assertRaises(HTTPException):
            verify_observation(created['id'],VerificationIn(verdict='继续观察',explanation='evidence'),date(2026,1,1),self.session)


class JournalIntegrityTests(unittest.TestCase):
    setUp = ReviewTests.setUp
    def trade(self, direction, qty, time):
        return JournalService().create_trade('000001',direction,10,qty,0,time,None,self.session)

    def test_edit_or_delete_buy_cannot_create_later_oversell(self):
        buy=self.trade('buy',100,datetime(2026,1,5,1))
        self.trade('sell',100,datetime(2026,1,6,1))
        with self.assertRaises(ValueError):
            JournalService().delete_trade(buy['id'],self.session)
        with self.assertRaises(ValueError):
            JournalService().update_trade(buy['id'],self.session,quantity=50)
        self.assertEqual(self.session.get(TradeJournal,buy['id']).quantity,100)

    def test_legacy_missing_buy_does_not_fabricate_profit(self):
        self.session.add(TradeJournal(stock_code='000001',direction='sell',price=10,quantity=100,fee=0,traded_at=datetime(2026,1,5)))
        self.session.commit()
        stats=JournalService().get_stats(self.session)
        self.assertIsNone(stats['total_realized'])
        self.assertIsNone(stats['win_rate'])
        self.assertEqual(stats['incomplete_sell_count'],1)

    def test_negative_fee_is_rejected(self):
        with self.assertRaises(ValueError):
            JournalService().create_trade('000001','buy',10,100,-1,datetime(2026,1,5),None,self.session)
        self.assertFalse(self.session.exec(select(TradeJournal)).all())

    def test_local_calendar_day_uses_utc_boundary(self):
        self.trade('buy',100,datetime(2026,1,5,16,30,tzinfo=timezone.utc))
        service=JournalService()
        self.assertEqual(len(service.list_trades(self.session,start=self.day,end=self.day)),1)
        self.assertEqual(len(service.list_trades(self.session,start=self.prev,end=self.prev)),0)
        self.assertEqual(service.list_trade_dates(2026,1,self.session),['2026-01-06'])


if __name__=='__main__':
    unittest.main()

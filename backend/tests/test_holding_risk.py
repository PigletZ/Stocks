import json
import unittest
from datetime import datetime, time, timedelta
from unittest.mock import Mock, patch

import pandas as pd

from sqlmodel import select

import test_system as fixtures
from app.models import (Bar, Holding, HoldingReconciliationSnapshot, HoldingSnapshotContext, IndexDaily,
                        ShortTermEvent, ShortTermPeriod, Stock, StockAdjustmentFactor, StockDailyQuote,
                        TradeJournal)
from app.services import holding_dashboard as board, holding_risk as risk
from app.services.short_term import SH, attach_holding_scope, monitoring_scope, persist
from app.services.short_term_monitor import scan_intraday


class HoldingRiskTests(unittest.TestCase):
    def setUp(self):
        fixtures.SystemTests.setUp(self)
        self.day = self.now.astimezone(SH).date()
        self.days = [self.day - timedelta(days=i) for i in reversed(range(21))]
        self.code = '000001'
        self.session.add(Stock(code=self.code, name='样本', exchange='SZ'))
        self.session.add(Holding(stock_code=self.code, cost_price=8, quantity=100,
                                 updated_at=datetime(2026, 10, 1), note='买入假设'))
        self.session.commit()
        self.scope = monitoring_scope(self.session, self.day, now=self.now)
        self.etf.cached_trade_dates = lambda *_: (self.days, self.now)
        self.policy = {'period_minutes': 30, 'planned_times': ['10:00', '10:30', '15:00']}

    def load(self):
        return board.dashboard(self.session, self.now, self.etf, self.policy)['items'][0]

    def daily(self):
        for d, price in zip(self.days, [5] * 17 + [12, 11, 10, 9]):
            self.session.add(StockDailyQuote(stock_code=self.code, trade_date=d, close=price,
                                             turnover_rate=25, amount=20000 if d == self.day else 10000))
            self.session.add(StockAdjustmentFactor(stock_code=self.code, trade_date=d, factor='1'))
            self.session.add(Bar(stock_code=self.code, interval='1d', timestamp=datetime.combine(d, time.min),
                                 open=price + 1.2, high=price + 1.6, low=price - .5, close=price, volume=100))
        self.session.add(IndexDaily(code='399001', name='基准', trade_date=self.day, change_pct=1, close=10,
                                    high=11, low=8, open=9, volume=100, amount=100, change=.1))
        self.session.commit()

    def test_daily_all_six_signals_and_no_duplicate_on_recapture(self):
        self.daily()
        _, events = board.daily_context(self.session, self.scope, self.days)
        self.assertEqual({e['kind'] for e in events if e['active']},
                         {'risk_churn','risk_stall','risk_gap','risk_support','risk_reversal','risk_lag'})
        attach_holding_scope(events, self.scope)
        self.assertEqual(persist(self.session, events, self.now), 6)
        self.scope['captured_at'] = (self.now + timedelta(seconds=20)).isoformat()
        _, again = board.daily_context(self.session, self.scope, self.days)
        attach_holding_scope(again, self.scope)
        self.assertEqual(persist(self.session, again, self.now), 0)

    def test_no_factor_no_close_risk_and_no_substitute_day(self):
        self.daily()
        last = self.session.exec(select(StockAdjustmentFactor).where(
            StockAdjustmentFactor.trade_date == self.day)).one()
        self.session.delete(last)
        self.session.commit()
        self.assertEqual(self.load()['checks'], [])

    def test_split_and_missing_day(self):
        self.daily()
        last = self.session.exec(select(StockAdjustmentFactor).where(
            StockAdjustmentFactor.trade_date == self.day)).one()
        last.factor = '2'
        self.session.add(last)
        self.session.commit()
        self.assertFalse(any(c['active'] for c in self.load()['checks'] if c['id'] != 'close-risk_reversal'))
        row = self.session.exec(select(StockDailyQuote).where(StockDailyQuote.trade_date == self.day)).one()
        self.session.delete(row)
        self.session.commit()
        view = self.load()
        self.assertNotEqual(view['expected_close'], view['closed'])
        self.assertFalse(view['checks'])

    def test_period_open_is_not_later_segment_and_future_bars_excluded(self):
        self.daily()
        self.now = datetime.combine(self.day, time(11, 5), tzinfo=SH)
        for hour, minute, op, price in [(10,30,10.7,9),(11,30,9,20)]:
            self.session.add(ShortTermPeriod(stock_code=self.code, bar_time=risk.time_utc(self.day,time(hour,minute)),
                                             opening=str(op), close=str(price), amount='100'))
        self.session.commit()
        item = self.load()
        self.assertEqual(item['price'], 9)
        ids = [r['id'] for r in item['checks'] if r['active']]
        self.assertIn('intraday-risk_support', ids)
        self.assertNotIn('intraday-risk_gap', ids)
        self.assertNotIn('close-risk_lag', ids)
        self.session.add(ShortTermPeriod(stock_code=self.code, bar_time=risk.time_utc(self.day,time(10)),
                                         opening='10.7', close='10.2', amount='100'))
        self.session.commit()
        self.assertIn('intraday-risk_gap', [r['id'] for r in self.load()['checks'] if r['active']])

    def test_no_fake_full_position_and_no_repeated_weight_alert(self):
        self.assertIsNone(self.load()['weight'])
        snapshot = HoldingReconciliationSnapshot(snapshot_date=self.day, fingerprint='fake',
            rows_json=json.dumps([{'code': self.code, 'quantity': 100, 'market_value': 900}]))
        self.session.add(snapshot)
        self.session.flush()
        context = HoldingSnapshotContext(snapshot_id=snapshot.id, complete=False, total_assets=1000)
        self.session.add(context)
        self.session.commit()
        self.assertIsNone(self.load()['weight'])
        context.complete = True
        self.session.add(context)
        self.session.commit()
        self.assertEqual(self.load()['weight'], 90)
        self.assertEqual(risk.refresh_weight(self.session, self.day, self.now), 1)
        self.session.commit()
        self.assertEqual(risk.refresh_weight(self.session, self.day, self.now), 0)
        self.assertEqual(self.session.exec(select(ShortTermEvent)).one().level, 2)
        snapshot.rows_json = json.dumps([{'code': self.code, 'quantity': 90, 'market_value': 810}])
        self.session.add(snapshot)
        self.session.commit()
        self.assertIsNone(self.load()['weight'])

    def test_disabled_and_no_data_coverage(self):
        self.assertEqual(self.load()['state'], '未取得当日样本')
        self.store.write('short-term-preferences', {'values': {'enabled': False}})
        self.assertEqual(self.load()['state'], '监控已暂停')
        self.store.write('short-term-preferences', {'values': {'include_holdings': False}})
        self.assertFalse(board.dashboard(self.session, self.now, self.etf, self.policy)['items'])

    def test_audit_is_explicit_minimal_cached_and_requires_reason(self):
        self.daily()
        view = board.dashboard(self.session, self.now, self.etf, self.policy)
        with patch.object(board, 'dashboard', return_value=view), patch.object(board, 'resolve_model', return_value='test'), \
                patch.object(board, 'request_audit', return_value={'counter_evidence': []}) as api:
            with self.assertRaises(ValueError):
                board.audit(self.session, self.code, ' ')
            with self.assertRaises(ValueError):
                board.audit(self.session, '600000', '理由')
            self.assertFalse(board.audit(self.session, self.code, '理由')['cached'])
            self.assertTrue(board.audit(self.session, self.code, '理由')['cached'])
            self.assertEqual(api.call_count, 1)
            data = json.dumps(api.call_args.args[0], ensure_ascii=False)
            for field in ('quantity', 'weight', 'cost_price', '买入假设', 'total_assets'):
                self.assertNotIn(field, data)

    def test_only_opted_in_aggregate_patterns_and_one_review_archived(self):
        from app.models import HoldingAuditHistory
        self.daily()
        view = board.dashboard(self.session, self.now, self.etf, self.policy)
        group = dict(key='early', flag=True, count=10, mean=-1.2, positive=3, note='secret')
        report = {'groups':[group,dict(group,key='heavy'),dict(group,key='weak',count=9)]}
        with patch.object(board,'dashboard',return_value=view), patch.object(board,'resolve_model',return_value='test'), \
                patch('app.services.trade_analysis.analyze',return_value=report), \
                patch.object(board,'request_audit',return_value={'next_checks':[]}) as api:
            board.audit(self.session,self.code,'假设',True)
            board.audit(self.session,self.code,'假设',True)
            data = api.call_args.args[0]['facts'][-1]
            self.assertEqual(data['id'],'patterns')
            self.assertEqual(len(data['groups']),1)
            self.assertNotIn('secret',json.dumps(data))
            self.assertEqual(self.session.exec(select(HoldingAuditHistory)).one().reason,'假设')

    def test_period_scan_triggers_notifies_and_resolves_without_a_watchlist(self):
        self.daily()
        now = self.now.replace(hour=2, minute=1)
        client = Mock()
        def sample(stamp, opening, closing):
            client.query.return_value = pd.DataFrame([{'ts_code': '000001.SZ', 'time': stamp,
                'open': opening, 'close': closing, 'amount': 10000}])
        sample('2026-11-19 10:00:00', 10.5, 9)
        report = scan_intraday(self.session, client, self.etf, self.store, now)
        self.assertEqual(report['fresh'], 1)
        self.assertEqual(report['monitored'], 1)
        rows = self.session.exec(select(ShortTermEvent).where(ShortTermEvent.kind.like('risk_%'))).all()
        self.assertEqual({r.kind for r in rows}, {'risk_gap','risk_support','risk_reversal'})
        self.assertTrue(all(r.notify and json.loads(r.snapshot_json)['holding']['quantity'] == 100 for r in rows))
        sample('2026-11-19 10:30:00', 9, 10.5)
        scan_intraday(self.session, client, self.etf, self.store, now + timedelta(minutes=30))
        rows = self.session.exec(select(ShortTermEvent).where(ShortTermEvent.kind.like('risk_%'),
                                                               ShortTermEvent.active == False)).all()
        self.assertEqual(len(rows), 3)

    def test_account_quote_is_not_a_verified_market_bar(self):
        self.daily()
        snapshot = HoldingReconciliationSnapshot(snapshot_date=self.day, fingerprint='sample',
            rows_json=json.dumps([{'code': self.code, 'quantity': 100, 'market_value': 900,
                                   'quote_price': 9, 'cost_price': 11}]))
        self.session.add(snapshot)
        self.session.commit()
        self.now = datetime.combine(self.day, time(13, 15), tzinfo=SH)
        item = self.load()
        self.assertEqual(item['broker_price'], 9)
        self.assertEqual(item['prior_low'], 9.5)
        self.assertIsNone(item['sample_time'])
        self.assertFalse(any(i['id'].startswith('intraday') for i in item['checks']))

    def test_old_buy_reason_does_not_cross_liquidation(self):
        for index, direction in enumerate(['buy', 'sell', 'buy']):
            self.session.add(TradeJournal(stock_code=self.code, direction=direction, quantity=100, price=9,
                traded_at=datetime(2026, 11, 10 + index), note='旧理由' if not index else '成交截图导入 · 费用待补'))
        self.session.commit()
        self.assertEqual(self.load()['reason'], '')

import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import Mock

import pandas as pd
import test_ledger_integrity as ledger
from fastapi import HTTPException
from sqlmodel import select

from app.models import (HoldingAuditHistory, IndexDaily, JournalAccountClose, StockAdjustmentFactor,
                        StockDailyQuote, StrategyShortSnapshot)
from app.routers.journal import HoldingSnapshotIn, create_holding_snapshot
from app.services import account_returns as account, holding_risk
from app.services.account_benchmark import sync_benchmark
from app.services.holding_scope import SH
from app.services.journal_checks import check
from app.services.runtime_state import SystemPreferences, save_preferences
from app.services.short_term import candidate, persist
from app.services.stock_journal import dossier


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.t = t = ledger.LedgerTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        self.s = t.session
        self.dates = [date(2026, 1, x) for x in (5, 6, 7, 8, 9, 12, 13)]
        self.now = datetime(2026, 1, 13, 21, tzinfo=SH)

    def calendar(self, a, b):
        return [d for d in self.dates if a <= d <= b], self.now

    def save(self, i, assets, flow, revision=None):
        return account.edit_close(self.s, self.dates[i], revision, dict(total_assets=assets, net_transfer=flow),
                                  self.now, self.calendar)

    def report(self):
        return account.report(self.s, self.now, self.calendar)

    def quote(self, i, price):
        d = self.dates[i]
        self.s.add(StockDailyQuote(stock_code=self.t.code, trade_date=d, close=price))
        self.s.add(StockAdjustmentFactor(stock_code=self.t.code, trade_date=d, factor='1'))
        self.s.commit()

    def index(self, i, price):
        self.s.add(IndexDaily(code='000001', name='上证指数', trade_date=self.dates[i], close=price,
                              open=price, high=price, low=price, volume=1, amount=1, change=0, change_pct=0))
        self.s.commit()

    def test_transfer_drawdown_and_missing_benchmark(self):
        for i, (assets, flow) in enumerate([(1000, 0), (2000, 1000), (1800, 0), (1900, -100), (2090, 0)]):
            self.save(i, assets, flow)
            if i != 2:
                self.index(i, 100+i)
        data = self.report()
        days, summary = data['days'], data['segments'][0]
        self.assertEqual([r['pnl'] for r in days], [None, 0, -200, 200, 190, None, None])
        self.assertEqual((summary['drawdown'], summary['recovery_days'], summary['change']), (10, 1, 10))
        self.assertEqual(days[4]['sh'], 4)
        self.assertIsNone(days[2]['sh'])
        self.assertIsNone(days[4]['csi'])

    def test_unverified_and_flow_gaps_are_not_zero(self):
        self.t.snap(None, day=self.dates[0])
        self.t.snap('14:58')
        self.t.snap('15:00', day=self.dates[2])
        self.t.snap('15:02', day=self.dates[3])
        self.save(4, 2020, 0)
        self.save(6, 3050, 0)
        rows = self.report()['days']
        self.assertEqual([r['source'] for r in rows[:3]], ['unverified', 'unverified', 'snapshot'])
        self.assertEqual(rows[3]['break_reason'], 'flow')
        self.assertEqual(rows[4]['pnl'], 20)
        self.assertIsNone(rows[6]['pnl'])
        self.assertEqual(rows[6]['nav'], 1)
        self.assertFalse(account.report(self.s, self.now, lambda *_: None)['segments'])

    def test_manual_revision_and_revert(self):
        self.t.snap('15:10')
        self.save(1, 2050, 50)
        first = self.s.get(JournalAccountClose, self.t.day).updated_at
        with self.assertRaises(HTTPException):
            self.save(1, 2090, 0)
        with self.assertRaises(HTTPException):
            self.save(1, 2050, 0, first-timedelta(seconds=1))
        with self.assertRaises(HTTPException):
            self.save(2, 100.001, 0)
        with self.assertRaises(HTTPException):
            account.edit_close(self.s, self.t.day, first, dict(total_assets=1, net_transfer=0), self.t.sale, self.calendar)
        account.edit_close(self.s, self.t.day, first)
        self.assertEqual(self.report()['days'][1]['assets'], 2000)

    def test_partial_does_not_erase_complete_and_missing_price(self):
        t = self.t
        t.trade(code='000002')
        t.trade()
        create_holding_snapshot(HoldingSnapshotIn(date=t.day, captured_time='10:10', complete=True,
            items=[dict(code=t.code, quantity=100, quantity_source='confirmed')], account=dict(total_assets=2000)), self.s)
        t.snap('11:15', complete=False)
        issues = check(self.s, t.sale, self.calendar)['issues']
        self.assertEqual(issues['fills'][0]['code'], '000002')
        self.assertIn('市值和现价', issues['snapshot'][0]['text'])
        self.assertFalse(holding_risk.account_snapshot(self.s, t.day, t.sale)[1])

    def test_missing_calendar_never_connects_distant_closes(self):
        for day in (date(2024, 12, 31), self.dates[0]):
            self.s.add(JournalAccountClose(trade_date=day, total_assets=2000, net_transfer=0))
        self.s.commit()
        def dates(a, b):
            if a.year == 2025:
                return None
            if a.year == 2024:
                return [date(2024, 12, 31)], self.now
            return self.calendar(a, b)
        data = account.report(self.s, self.now, dates)
        self.assertEqual(data['missing_years'], [2025])
        self.assertEqual([r['count'] for r in data['segments']], [0, 0])
        self.assertIsNone(data['days'][1]['pnl'])

    def test_manual_close_can_be_corrected_only_once_per_revision(self):
        self.save(0, 2000, 0)
        first = self.s.get(JournalAccountClose, self.dates[0]).updated_at
        account.edit_close(self.s, self.dates[0], first, dict(total_assets=2050, net_transfer=50),
                           self.now+timedelta(seconds=1), self.calendar)
        with self.assertRaises(HTTPException):
            account.edit_close(self.s, self.dates[0], first)
        self.assertEqual(self.report()['days'][0]['assets'], 2050)

    def test_close_wait_failed_ready_and_deadline(self):
        t = self.t
        t.trade()
        self.quote(0, 10)
        save_preferences(SystemPreferences(data_ready_hour=18), t.store)
        def state(hour):
            return check(self.s, t.sale.replace(hour=hour), self.calendar)['quote_state']
        self.assertEqual(state(16), 'waiting')
        self.assertEqual(state(18), 'missing')
        t.store.write('job-quotes', dict(finished_at=t.sale.replace(hour=16).isoformat(), status='error', failed=1))
        self.assertEqual(state(17), 'failed')
        self.quote(1, 11)
        self.assertEqual(state(17), 'ready')

    def test_ledger_episodes_and_timeline(self):
        t = self.t
        t.trade(qty=200, fee=2)
        t.trade('sell', 100, 11, fee=1)
        t.trade('sell', 100, 9, fee=1, at=t.sale+timedelta(days=2))
        for i, p in enumerate([11, 10, 8, 25]):
            self.quote(i, p)
        t.snap('13:10', 200)
        for n, (hit, level) in enumerate([(True,1), (True,2), (True,1), (False,1), (True,1)]):
            clock = datetime(2026, 1, 6, 3, n)
            item = candidate(t.day, 'intraday', 'risk_price', t.code, '价格风险', level, 10, 11, '测试',
                             str(clock), triggered=hit)
            persist(self.s, [item], clock)
        result = dossier(self.s, t.code, self.now, self.calendar)
        self.assertEqual([r['remaining'] for r in result['trades']], [0, 100, 200])
        self.assertEqual(result['trades'][1]['cost'], 10.01)
        self.assertEqual(result['snapshots'][0]['weight'], 100)
        period = result['periods'][0]
        self.assertEqual((period['high'], period['low'], period['realized']), (198, -201, -4))
        self.assertEqual([r['action'] for r in result['risks']], ['触发','升级','降级','解除','再次触发'])
        self.assertEqual(self.report()['contributions'][0]['pnl'], -4)
        self.assertFalse(dossier(self.s, '000002', self.now, self.calendar)['trades'])

    def test_no_future_membership_pending_fee_or_fake_audit(self):
        t = self.t
        t.trade(at=t.sale, mode='pending')
        self.quote(1, 10)
        self.quote(6, 11)
        self.s.add(StrategyShortSnapshot(trade_date=self.dates[0], captured_at=datetime(2026,1,6,7),
                                        payload_json=json.dumps({'items': [{'code': t.code}]})))
        self.s.add(HoldingAuditHistory(code=t.code, created_at=datetime(2026,1,6,7), reason='核对',
            report_json=json.dumps(dict(model='test', result={}, labels={}))))
        self.s.commit()
        result = dossier(self.s, t.code, self.now, self.calendar)
        self.assertIsNone(result['trades'][0]['short'])
        self.assertIsNone(result['periods'][0]['high'])
        self.assertIsNone(self.report()['contributions'][0]['pnl'])
        self.assertEqual(result['audits'][0]['after'], 10)
        self.assertFalse(dossier(self.s, t.code, t.sale-timedelta(hours=1), self.calendar)['audits'])

    def test_benchmark_sync_is_separate_and_idempotent(self):
        self.index(0, 10)
        self.index(1, 11)
        client = Mock()
        client.index_daily.return_value = pd.DataFrame([dict(ts_code='000300.SH', trade_date=d.strftime('%Y%m%d'),
            open=1, low=1, high=2, close=2, change=1, pct_chg=100, vol=10, amount=10) for d in self.dates])
        self.assertEqual(sync_benchmark(self.s, self.t.day, client), 2)
        self.assertEqual(sync_benchmark(self.s, self.t.day, client), 0)
        self.assertEqual(client.index_daily.call_count, 1)
        self.assertEqual(len(self.s.exec(select(IndexDaily)).all()), 4)

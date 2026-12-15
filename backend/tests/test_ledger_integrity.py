"""Regression cases for screenshot time, settlement and draft isolation."""
import unittest
from datetime import datetime, time, timedelta
from unittest.mock import patch
from fastapi import HTTPException

from pydantic import ValidationError
import test_system as fixtures
from sqlmodel import select

from app.models import Stock, TradeImportDraft, TradeJournal, ShortTermPeriod, TradeFeeRecord
from app.routers.journal import (ConfirmDrafts, FillBatch, HoldingSnapshotIn, TradeIn, confirm_drafts,
                                 create_holding_snapshot, holding_snapshot, holding_snapshots,
                                 import_fills, list_drafts, discard_draft)
from app.services import holding_risk as risk, holding_dashboard as board
from app.services.holding_scope import SH
from app.services.journal_service import JournalService
from app.services.trade_analysis import analyze
from app.services.trade_fees import estimate, Rates


class LedgerTests(unittest.TestCase):
    def setUp(self):
        fixtures.SystemTests.setUp(self)
        self.journal = JournalService()
        self.day = datetime(2026, 1, 6, 12, tzinfo=SH).date()
        self.buy = datetime(2026, 1, 5, 10, tzinfo=SH)
        self.sale = datetime(2026, 1, 6, 14, tzinfo=SH)
        self.code = '000001'
        for code in [self.code, '000002']:
            self.session.add(Stock(code=code, name='测试'+code, exchange='SZ'))
        self.session.commit()

    def trade(self, side='buy', qty=100, price=10, fee=0, mode='confirmed', at=None, code=None):
        return self.journal.create_trade(code or self.code, side, price, qty, fee,
                at or (self.buy if side == 'buy' else self.sale), None, self.session, mode)

    def snap(self, clock, qty=100, complete=True, day=None):
        return create_holding_snapshot(HoldingSnapshotIn(date=day or self.day, captured_time=clock,
            items=[dict(code=self.code, quantity=qty, quantity_source='confirmed', quote_price=10, market_value=10*qty)],
            complete=complete, account=dict(total_assets=2000, market_value=10*qty)), self.session)

    def test_clock_inclusive_and_old_date_only_reconciliation(self):
        self.trade()
        morning = self.snap('10:30')
        self.trade('sell', 30, at=self.sale.replace(second=15))
        later = self.snap('14:00', 70)
        self.assertEqual(holding_snapshot(morning['id'], self.session)['items'][0]['difference'], 0)
        self.assertEqual(later['items'][0]['ledger_quantity'], 70)
        self.assertEqual(self.snap('14:00:14')['items'][0]['ledger_quantity'], 100)
        self.assertEqual(self.snap('14:00:15',70)['items'][0]['ledger_quantity'], 70)
        self.assertEqual(self.snap(None)['items'][0]['difference'], 30)
        self.assertEqual(self.snap('10:30')['id'], morning['id'])
        self.snap('09:50')
        self.snap('14:30',70,False)
        self.assertEqual(holding_snapshots(self.session)[0]['captured_time'], '14:30')
        self.assertEqual(risk.account_snapshot(self.session,self.day)[1][self.code], (70,35))
        with self.assertRaises(ValidationError):
            self.snap('25:01')
        with patch('app.services.holding_reconciliation.utc_now',return_value=self.sale):
            with self.assertRaisesRegex(HTTPException,'截图时间'):
                self.snap('15:30')

    def test_closed_position_does_not_pollute_next_snapshot(self):
        self.trade(mode='pending')
        self.trade('sell')
        self.trade(at=self.sale + timedelta(minutes=5))
        self.assertNotIn('有待补费用', self.snap('14:10')['items'][0]['issues'])

    def test_pending_fees_on_either_leg_do_not_win(self):
        buy = self.trade(mode='pending')
        sell = self.trade('sell', price=10.02, mode='pending')
        for identifier in [buy['id'], sell['id']]:
            stats = self.journal.get_stats(self.session)
            self.assertEqual((stats['win_count'], stats['pending_sells'], stats['win_rate']), (0,1,None))
            self.assertIsNone(stats['total_realized'])
            report = analyze(self.session, self.now, lambda a,b:None)
            self.assertEqual(report['closed'], 0)
            self.assertIsNone(report['items'][0]['pnl'])
            self.assertIsNone(report['items'][1]['net_return'])
            self.journal.update_trade(identifier, self.session, fee=5)
        stats = self.journal.get_stats(self.session)
        self.assertEqual((stats['total_realized'], stats['loss_count'], stats['win_rate']), (-8,1,0))

    def test_estimate_propagates_across_mixed_lots_and_flat_is_separate(self):
        fee = estimate(10,100,'buy',Rates())['total']
        self.trade(qty=200)
        self.trade(fee=fee, mode='estimated')
        self.trade('sell')
        self.trade('sell',200,11,at=self.sale+timedelta(minutes=1))
        stats = self.journal.get_stats(self.session)
        self.assertEqual([stats[k] for k in ['total_realized','win_count','loss_count','flat_count','estimated_sells']],
                         [0,0,0,1,1])
        self.assertEqual(stats['estimated_realized'], 200-fee)
        report = analyze(self.session, self.now, lambda a,b:None)
        self.assertEqual((report['closed'],report['flat'],report['items'][0]['settlement']), (1,1,'estimated'))
        self.assertEqual(report['holding_groups'][0]['count'], 1)

    def test_future_never_enters_stats_or_inventory(self):
        future = datetime.now(SH) + timedelta(days=1)
        row = self.trade()
        with self.assertRaisesRegex(ValueError,'当前时间'):
            self.trade(at=future)
        with self.assertRaisesRegex(ValueError,'当前时间'):
            self.journal.update_trade(row['id'], self.session, traded_at=future)
        with self.assertRaises(ValidationError):
            TradeIn(stock_code=self.code, direction='buy', price=1, quantity=1, traded_at='2026-01-01T00:00:00')
        self.session.add(TradeJournal(stock_code=self.code, direction='sell', quantity=100, price=21,
                                     traded_at=future.replace(tzinfo=None)))
        self.session.commit()
        self.assertEqual(self.journal.get_stats(self.session)['sell_count'],0)
        self.assertEqual(self.journal.get_positions(self.session)[0]['quantity'],100)

    def batch(self, *items):
        return import_fills(FillBatch(items=list(items),allow_pending_fees=True,defer_oversells=True), self.session)

    def fill(self, side='buy', qty=100, code='000001'):
        return dict(stock_code=code, quantity=qty, price=10, amount=qty*10, direction=side,
                    traded_at=self.buy if side=='buy' else self.sale, fee=None)

    def test_defer_stock_recheck_deduplicate_and_commit_once(self):
        batch = [self.fill('sell',300), self.fill(qty=200),self.fill(code='000002')]
        self.assertEqual(self.batch(*batch),{'deferred':2,'inserted':1,'skipped':[]})
        self.assertEqual(self.batch(*batch)['skipped'],[1,2,3])
        self.assertEqual(self.journal.get_stats(self.session)['buy_count'],1)
        self.assertNotIn(self.code,self.journal.get_position_map(self.session))
        group, = list_drafts(self.session)
        self.assertIn('100 股',group['problem'])
        stale = ConfirmDrafts(code=self.code,ids=[i['id'] for i in group['items']])
        with self.assertRaisesRegex(HTTPException,'100 股'):
            confirm_drafts(stale,self.session)
        self.assertEqual(self.batch(self.fill())['deferred'],1)
        with self.assertRaisesRegex(HTTPException,'已变化'):
            confirm_drafts(stale,self.session)
        group, = list_drafts(self.session)
        self.assertFalse(group['problem'])
        self.assertEqual(self.journal.get_stats(self.session)['buy_count'],1)
        updated = ConfirmDrafts(code=self.code,ids=[i['id'] for i in group['items']])
        self.assertEqual(confirm_drafts(updated,self.session)['inserted'],3)
        self.assertFalse(list_drafts(self.session))
        with self.assertRaisesRegex(HTTPException,'已变化'):
            confirm_drafts(updated,self.session)
        self.assertEqual(self.batch(*batch)['inserted'],0)
        self.assertEqual(self.journal.get_stats(self.session)['pending_sells'],1)
        self.assertEqual(len(self.session.exec(select(TradeFeeRecord)).all()),4)

    def test_manual_duplicate_and_discard_are_isolated(self):
        self.batch(self.fill('sell',300),self.fill(qty=200))
        self.trade(qty=200)
        self.trade()
        group, = list_drafts(self.session)
        self.assertTrue(group['items'][0]['duplicate'])
        self.assertEqual(group['count'],1)
        discard_draft(group['items'][0]['id'],self.session)
        self.assertEqual(self.journal.get_stats(self.session)['buy_count'],2)
        group, = list_drafts(self.session)
        self.assertEqual(len(group['items']),1)
        self.assertEqual(confirm_drafts(ConfirmDrafts(code=self.code,ids=[group['items'][0]['id']]),self.session)['inserted'],1)
        self.assertEqual(self.session.exec(select(TradeImportDraft)).all(),[])

    def test_deferred_estimate_keeps_original_rate_and_draft_retries_do_not_reprice(self):
        row = self.fill('sell')
        row.update(fee=estimate(10,100,'sell',Rates())['total'], fee_mode='estimated')
        self.batch(row)
        self.trade()
        group, = list_drafts(self.session)
        with patch('app.services.trade_fees.profile', return_value=Rates(minimum=8)):
            confirm_drafts(ConfirmDrafts(code=self.code,ids=[group['items'][0]['id']]), self.session)
        sale = self.journal.list_trades(self.session)[0]
        self.assertEqual((sale['fee_mode'],sale['fee_details']['rates']['minimum']), ('estimated',5))
        self.assertEqual(self.journal.get_stats(self.session)['estimated_sells'],1)
        self.assertEqual(self.session.exec(select(TradeImportDraft)).all(),[])

    def test_projection_never_triggers_concentration_or_uses_stale_prices(self):
        self.trade(at=self.buy-timedelta(days=1))
        self.snap(None,day=self.buy.date())
        self.etf.cached_trade_dates = lambda *_: ([self.buy.date(),self.day], self.now)
        def dashboard():
            return board.dashboard(self.session, self.sale, self.etf, {'period_minutes':30, 'planned_times':['13:30']})
        self.assertTrue(dashboard()['remind_snapshot'])
        self.assertIsNone(dashboard()['items'][0]['estimate'])
        self.session.add(ShortTermPeriod(stock_code=self.code,bar_time=risk.time_utc(self.day,time(13,30)),
                                        opening='11',close='12',amount='100'))
        self.session.commit()
        view = dashboard()['items'][0]
        self.assertEqual(view['estimate']['weight'],54.55)
        self.assertEqual(view['estimate']['scenarios'][0]['impact'],-5.45)
        self.assertIsNone(view['weight'])
        self.assertNotIn('close-risk_weight',[r['id'] for r in view['checks']])
        self.trade(at=self.sale-timedelta(hours=2))
        self.trade('sell',at=self.sale-timedelta(hours=1))
        self.assertIsNone(dashboard()['items'][0]['estimate'])
        self.snap('13:15')
        self.assertFalse(dashboard()['remind_snapshot'])
        self.assertEqual(dashboard()['items'][0]['estimate']['weight'],54.55)
        self.snap('13:45',complete=False)
        self.assertIsNone(dashboard()['items'][0]['estimate'])

    def test_missing_evidence_never_resolves_a_risk(self):
        def check(active, level):
            return dict(subject=self.code,mode='intraday',kind='risk_gap',active=active,level=level,
                        snapshot=dict(risk='高开低走',observed_at='test'))
        self.assertEqual(board.risk_changes([], [check(True,2)]),{})
        old = [check(True,2)]
        self.assertEqual(board.risk_changes([check(True,1)],old)[self.code][0]['change'],'缓解')
        self.assertEqual(board.risk_changes([check(False,1)],old)[self.code][0]['change'],'已解除')

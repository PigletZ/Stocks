import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from sqlmodel import SQLModel, Session, create_engine, select

with patch.dict(os.environ, {
    'AUTH_USERNAME': 'strategy-fixture',
    'AUTH_PASSWORD': 'fixture-only',
    'AUTH_SECRET': 'strategy-fixture-signing-key-' * 3,
}):
    from app.models import IndexDaily, Stock, StockAdjustmentFactor, StockDailyQuote, WatchlistItem
    from app.services.strategy_discovery import diagnose, discover


class StrategyDiscoveryTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        SQLModel.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(engine.dispose)
        self.addCleanup(self.session.close)
        self.now = datetime(2026, 12, 3, 6, tzinfo=timezone.utc)
        self.today = date(2026, 12, 3)
        self.days = [self.today - timedelta(days=i) for i in range(45, 0, -1)
                     if (self.today - timedelta(days=i)).weekday() < 5][-21:]
        self.trade_date = self.days[-1]

    def calendar(self, start, end):
        return [day for day in self.days + [self.today] if start <= day <= end], self.now

    def seed(self, code, name='样本', final_price=21, amount=150_000_000, missing_factor=None,
             list_date=date(2018, 1, 1), earlier_prices=None, exchange='SH', industry=None,
             baseline_amount=100_000_000):
        self.session.add(Stock(code=code, exchange=exchange, name=name, list_date=list_date, industry=industry))
        earlier_prices = earlier_prices or [10] * 20
        for day, price in zip(self.days, earlier_prices + [final_price]):
            self.session.add(StockDailyQuote(stock_code=code, trade_date=day, close=price,
                                             amount=amount if day == self.trade_date else baseline_amount))
            if day != missing_factor:
                self.session.add(StockAdjustmentFactor(stock_code=code, trade_date=day,
                                                       factor='1' if day == self.trade_date else '2'))
        self.session.commit()

    def read(self, **kwargs):
        return discover(self.session, now=self.now, calendar=self.calendar, **kwargs)

    def seed_index(self, code, closes):
        for day, close in zip(self.days[-len(closes):], closes):
            self.session.add(IndexDaily(code=code, name='测试指数', trade_date=day,
                                        open=close, close=close, high=close, low=close,
                                        volume=1, amount=1, change=0, change_pct=0))
        self.session.commit()

    def test_adjusted_breakout_amount_baseline_order_and_watchlist(self):
        # 原始价 10 -> 21，复权后是 20 -> 21。当日既不进突破基准，也不进成交额基准。
        self.seed('600001', amount=150_000_000)
        self.seed('600002', amount=220_000_000)
        self.seed('600003', amount=149_999_999)
        self.seed('600004', final_price=22)
        self.seed('600005', name='*ST示例')
        self.seed('688001')
        self.seed('600006', list_date=self.trade_date - timedelta(days=100))
        self.seed('600007', earlier_prices=[5] * 10 + [10] * 10)
        self.seed('600008', amount=99_999_999)
        self.session.add(WatchlistItem(stock_code='600001'))
        self.session.commit()

        result = self.read()
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['date'], str(self.trade_date))
        self.assertEqual([row['code'] for row in result['items']], ['600002', '600001'])
        boundary = result['items'][1]
        self.assertTrue(boundary['watched'])
        self.assertEqual(boundary['daily_change_pct'], 5)
        self.assertEqual(boundary['breakout_level'], 20)
        self.assertEqual(boundary['amount_multiple'], 1.5)
        self.assertEqual(boundary['typical_amount'], 100_000_000)
        self.assertEqual(result['coverage']['universe'], 6)
        self.assertEqual(result['coverage']['evaluated'], 5)

    def test_missing_factor_never_falls_back_to_raw_and_is_distinct_from_zero_candidates(self):
        self.seed('600001', missing_factor=self.days[-4])
        result = self.read()
        self.assertEqual(result['status'], 'history_missing')
        self.assertIsNone(result['total'])
        self.assertEqual(result['coverage']['liquid'], 1)
        self.assertEqual(result['coverage']['evaluated'], 0)
        self.seed('600002', amount=140_000_000)
        result = self.read()
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['total'], 0)
        self.assertEqual(result['coverage']['evaluated'], 1)

    def test_date_guards_and_stale_default_show_exact_trade_dates(self):
        self.seed('600001')
        self.assertEqual(self.read(target=self.today)['status'], 'session_open')
        self.assertEqual(self.read(target=date(2026, 11, 29))['status'], 'non_trading_day')
        self.assertEqual(self.read(target=self.trade_date)['date'], str(self.trade_date))
        with self.assertRaises(ValueError):
            self.read(target=self.today + timedelta(days=1))
        self.now += timedelta(hours=2)
        latest = self.read()
        self.assertEqual(latest['latest_closed'], str(self.today))
        self.assertEqual(latest['latest_available'], str(self.trade_date))
        self.assertEqual(latest['date'], str(self.trade_date))
        self.assertEqual(self.read(target=self.today)['status'], 'quotes_missing')

    def test_no_official_calendar_does_not_use_cached_quotes_as_trading_calendar(self):
        self.seed('600001')
        result = discover(self.session, now=self.now, calendar=lambda *_: None)
        self.assertEqual(result['status'], 'calendar_missing')
        self.assertIsNone(result['date'])
        self.assertIsNone(result['total'])

    def test_diagnosis_and_each_observation_list_share_the_same_boundaries(self):
        self.seed('600001', final_price=20.4)
        self.seed('600002', final_price=20.3)
        self.seed('600003', earlier_prices=[5] * 10 + [10] * 10)
        self.seed('600004', final_price=20.29)
        self.seed('600005', final_price=20.35, amount=99_999_999)
        self.seed('600006', missing_factor=self.days[-4])
        self.seed('300001', final_price=20.35, exchange='SZ')

        codes = {'candidate': '600001', 'near': '600002', 'extended': '600003'}
        for view, code in codes.items():
            result = self.read(view=view)
            self.assertEqual(result['counts'], dict.fromkeys(codes, 1))
            self.assertEqual([row['code'] for row in result['items']], [code])
            detail = diagnose(self.session, code, now=self.now, calendar=self.calendar)
            self.assertEqual(len(detail['history']), 10)
            self.assertEqual(detail['history'][0]['state'], view)
            self.assertEqual(detail['date'], str(self.trade_date))
            failed = [key for key, passed in detail['history'][0]['checks'].items() if not passed]
            self.assertEqual(failed, {'candidate': [], 'near': ['daily_change'], 'extended': ['average_distance']}[view])
            self.assertEqual(detail['history'][-1]['state'], 'data_missing')

        for code, state in [('600004', 'not_matched'), ('600005', 'not_matched'),
                            ('600006', 'data_missing'), ('300001', 'out_of_universe')]:
            row = diagnose(self.session, code, now=self.now, calendar=self.calendar)['history'][0]
            self.assertEqual(row['state'], state)
        self.assertIsNone(diagnose(self.session, '600999', now=self.now, calendar=self.calendar))

    def test_other_boards_provide_same_industry_evidence_without_changing_candidates(self):
        industry = '元器件'
        self.seed('600001', industry=industry)
        original = self.read()
        self.seed('300001', final_price=22, exchange='SZ', industry=industry)
        self.seed('688001', final_price=23, industry=industry)
        self.seed('920001', final_price=24, amount=30_000_000, baseline_amount=20_000_000,
                  exchange='BJ', industry=industry)
        self.seed('920002', final_price=24, amount=29_999_999, baseline_amount=15_000_000,
                  exchange='BJ', industry=industry)
        self.seed('301001', exchange='SZ', industry=industry, missing_factor=self.days[-3])
        self.seed('300002', exchange='SZ', industry='软件服务')
        self.seed('688002', name='*ST例子', industry=industry)

        result = self.read()
        self.assertEqual(result['total'], original['total'])
        self.assertEqual(result['coverage'], original['coverage'])
        self.assertEqual([row['code'] for row in result['items']], ['600001'])
        boards = {row['board']: row for row in result['items'][0]['peer_evidence']}
        for board, code, counts in [
            ('chinext', '300001', (2, 1, 1)),
            ('star', '688001', (1, 1, 1)),
            ('beijing', '920001', (2, 2, 1)),
        ]:
            group = boards[board]
            self.assertEqual((group['pool'], group['evaluated'], group['matches']), counts)
            self.assertEqual([row['code'] for row in group['examples']], [code])
            self.assertGreater(group['examples'][0]['daily_change_pct'], 7)

    def test_index_confirmation_uses_same_market_and_same_closed_session(self):
        self.seed('600001', industry='元器件')
        self.seed('600002', final_price=20.4)
        self.seed('000001', exchange='SZ')
        self.seed('300001', exchange='SZ', industry='元器件')
        self.seed_index('000001', [100] * 5 + [101.5])
        self.seed_index('399001', [110] * 4 + [100, 100.5])
        self.seed_index('399006', [100] * 5 + [100.3])

        by_code = {row['code']: row for row in self.read()['items']}
        self.assertEqual(set(by_code), {'600001', '600002', '000001'})
        sh = by_code['600001']['index_confirmation']
        self.assertEqual((sh['code'], sh['status'], sh['excess_pct']), ('000001', 'aligned', 3.5))
        self.assertEqual(by_code['600002']['index_confirmation']['status'], 'inactive')
        sz = by_code['000001']['index_confirmation']
        self.assertEqual((sz['code'], sz['status']), ('399001', 'inactive'))
        self.assertGreater(sz['change_pct'], 0.3)
        self.assertLess(sz['average_distance_pct'], 0)
        peer = by_code['600001']['peer_evidence'][0]['examples'][0]['index_confirmation']
        self.assertEqual((peer['code'], peer['status']), ('399006', 'aligned'))

        missing = self.session.exec(select(IndexDaily).where(
            IndexDaily.code == '000001', IndexDaily.trade_date == self.days[-4]
        )).one()
        self.session.delete(missing)
        self.session.commit()
        updated = next(row for row in self.read()['items'] if row['code'] == '600001')['index_confirmation']
        self.assertEqual((updated['status'], updated['valid_days'], updated['required_days']), ('unknown', 5, 6))
        self.assertEqual(updated['change_pct'], 1.5)
        self.assertIsNone(updated['average_distance_pct'])

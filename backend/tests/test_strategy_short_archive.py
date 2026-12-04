import os
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlmodel import SQLModel, Session, create_engine, select

from unittest.mock import patch

with patch.dict(os.environ, {
    'AUTH_USERNAME': 'archive-fixture', 'AUTH_PASSWORD': 'fixture-only', 'AUTH_SECRET': 'fixture-signing-key-' * 3,
}):
    from app.models import Stock, StockAdjustmentFactor, StockDailyQuote, StrategyShortSnapshot, WatchlistItem
    from app.services.strategy_discovery import discover
    from app.services.strategy_execution import execution_path
    from app.services.strategy_repair_lifecycle import FOLLOW_DAYS, close_repair, entry_basis
    from app.services.strategy_short_archive import archive_outcomes, archive_short_list


class ShortArchiveTests(unittest.TestCase):
    def test_exit_locked_removes_sample_from_executable_cohort(self):
        entry = (10, 10.4, 9.8, 10.2, 100)
        exit_bar = (9, 9, 9, 9, 85)
        prices = [(10.2, 1000, 1), (10.4, 1000, 1), (9, 1000, 1)]
        self.assertEqual(execution_path(entry, exit_bar, prices, Decimal('10'), Decimal('100'), Decimal('101')),
                         ('exit_locked', None, None))
        result = execution_path(entry, (9.1, 9.4, 8.9, 9, 85), prices,
                                Decimal('10'), Decimal('100'), Decimal('101'))
        self.assertEqual(result[0], 'simulated')
        self.assertAlmostEqual(result[1], -11.25)
        self.assertAlmostEqual(result[2], (9 / 10.4 - 1) * 100)

    def test_frozen_rank_survives_quote_revision_and_live_watchlist_updates(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine)
        day = date(2026, 12, 4)
        now = datetime(2026, 12, 4, 11, tzinfo=timezone.utc)
        days = [day - timedelta(days=delta) for delta in reversed(range(36))
                if (day - timedelta(days=delta)).weekday() < 5]

        def calendar(start, end):
            return [item for item in days if start <= item <= end], now

        with Session(engine) as session:
            for i in range(1, 12):
                code = f'6000{i:02}'
                session.add(Stock(code=code, name=code, exchange='SH', list_date=date(2020, 1, 1), industry='食品'))
                for current in days:
                    session.add(StockDailyQuote(stock_code=code, trade_date=current, close=10.4 if current == day else 10,
                                                 amount=(160 + i) * 10**6 if current == day else 10**8))
                    session.add(StockAdjustmentFactor(stock_code=code, trade_date=current, factor='1'))
            session.commit()
            self.assertTrue(archive_short_list.__wrapped__(session, now, calendar))
            before = session.get(StrategyShortSnapshot, day).payload_json
            selected = session.exec(select(StockDailyQuote).where(StockDailyQuote.stock_code == '600011',
                                                                  StockDailyQuote.trade_date == day)).one()
            selected.close = 9
            session.add(WatchlistItem(stock_code='600011'))
            session.commit()
            self.assertFalse(archive_short_list.__wrapped__(session, now, calendar))
            result = discover(session, day, now=now, calendar=calendar)
            self.assertEqual(result['items'][0]['code'], '600011')
            self.assertTrue(result['items'][0]['watched'])
            self.assertEqual(session.get(StrategyShortSnapshot, day).payload_json, before)
            groups = archive_outcomes(session, day, now=now, calendar=calendar)['groups']
            self.assertEqual([groups[key]['pending'] for key in ('top5', 'top10', 'all')], [5, 10, 11])

    def test_value_closure_requires_price_contribution_and_keeps_expiry(self):
        day = date(2026, 12, 4)
        prior = {'industry': '食品', 'stalled_days': 2}
        basis = entry_basis({'discount': .30, 'normalized_profit': 100, 'normalized_pe': 7,
                             'market_cap': 700, 'close': 10, 'peer_pe': 10}, '2026-11-27')
        row = {'entry_basis': basis, 'risk': None, 'first_signal': '2026-11-27',
               'confirmed_on': '2026-11-30', 'hit': False}
        current = {'discount': .08, 'industry': '食品', 'market_cap': 920, 'normalized_profit': 100, 'close': 12}
        self.assertEqual(close_repair(row, prior, current, day, consecutive=True, recovered=False), 'completed')
        self.assertIsNone(close_repair(row, prior, {**current, 'market_cap': 700, 'close': 10}, day,
                                       consecutive=True, recovered=False))
        self.assertEqual(close_repair(row, prior, {**current, 'discount': .32}, day,
                                      consecutive=True, recovered=False), 'interrupted')
        row['first_signal'] = str(day - timedelta(days=FOLLOW_DAYS))
        self.assertEqual(close_repair(row, prior, None, day, consecutive=True, recovered=False), 'expired')
        self.assertIsNone(close_repair(row, prior, None, day, consecutive=True, recovered=True))

import os
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlmodel import SQLModel, Session, create_engine, select

from unittest.mock import patch

with patch.dict(os.environ, {
    'AUTH_USERNAME': 'archive-fixture', 'AUTH_PASSWORD': 'fixture-only', 'AUTH_SECRET': 'fixture-signing-key-' * 3,
}):
    from app.models import ShortTermEvent, Stock, StockAdjustmentFactor, StockDailyQuote, StrategyShortSnapshot, WatchlistItem
    from app.services.strategy_archive_status import record_attempt, record_unsaved
    from app.services.strategy_discovery import discover
    from app.services.strategy_execution import execution_path
    from app.services.strategy_repair_lifecycle import FOLLOW_DAYS, close_repair, compare_fixed_peers, entry_basis
    from app.services.strategy_short_archive import archive_outcomes, archive_short_list
    from app.services.strategy_observation_portfolio import observation_portfolio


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
        peers = {f'60000{i}': 10 for i in range(1, 6)}
        basis = entry_basis({'discount': .30, 'normalized_profit': 100, 'normalized_pe': 7, 'industry': '食品',
                             'market_cap': 700, 'close': 10, 'peer_pe': 10}, '2026-11-27', peers)
        row = {'entry_basis': basis, 'risk': None, 'first_signal': '2026-11-27',
               'confirmed_on': '2026-11-30', 'hit': False}
        current = {'discount': .08, 'industry': '食品', 'market_cap': 920, 'normalized_profit': 100, 'close': 12}
        quotes = {code: ['食品', 100, 10] for code in peers}
        row['fixed_peers'] = compare_fixed_peers(basis, current, quotes)
        self.assertEqual(close_repair(row, prior, current, day, consecutive=True, recovered=False), 'completed')
        shallow = {**current, 'market_cap': 700, 'close': 10}
        row['fixed_peers'] = compare_fixed_peers(basis, shallow, {code: ['食品', 100, 7.6] for code in peers})
        self.assertAlmostEqual(row['fixed_peers']['price_effect'], 0)
        self.assertGreater(row['fixed_peers']['peer_effect'], .2)
        self.assertIsNone(close_repair(row, prior, shallow, day, consecutive=True, recovered=False))
        weak = {**current, 'market_cap': 680, 'close': 9.9}
        row['fixed_peers'] = compare_fixed_peers(basis, weak, quotes)
        self.assertEqual(close_repair(row, prior, weak, day, consecutive=True, recovered=False), 'interrupted')
        self.assertIsNone(compare_fixed_peers(basis, current, {code: row for code, row in list(quotes.items())[:4]}))
        row['first_signal'] = str(day - timedelta(days=FOLLOW_DAYS))
        self.assertEqual(close_repair(row, prior, None, day, consecutive=True, recovered=False), 'expired')
        self.assertIsNone(close_repair(row, prior, None, day, consecutive=True, recovered=True))

    def test_archive_alert_is_once_and_resolves_on_same_day_recovery(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine)
        day = date(2026, 12, 7)
        with Session(engine) as session:
            retry = datetime(2026, 12, 7, 12, 30, tzinfo=timezone.utc)
            last = datetime(2026, 12, 7, 14, 15, tzinfo=timezone.utc)
            record_unsaved(session, day, retry, 'quotes_missing')
            self.assertFalse(session.exec(select(ShortTermEvent)).all())
            for _ in range(2):
                record_unsaved(session, day, last, 'quotes_missing')
            self.assertEqual(len(session.exec(select(ShortTermEvent)).all()), 1)
            record_attempt(session, day, last + timedelta(minutes=5), 'frozen', '已保存正式榜')
            records = session.exec(select(ShortTermEvent).order_by(ShortTermEvent.id)).all()
            self.assertEqual([row.active for row in records], [True, False])
            self.assertEqual(records[0].event_key, records[-1].event_key)

    def test_portfolio_leaves_cash_and_retains_locked_exit(self):
        days = [date(2026, 12, i) for i in range(7, 12)]
        signals = {days[0]: ['A', 'B'], days[1]: ['A']}
        quotes = {'A': dict(zip(days, [(10, 100, 1)] * 3 + [(9, 100, 1), (9.2, 100, 1)])),
                  'B': {days[0]: (10, 100, 1), days[1]: (11, 100, 1)}}
        bars = {('A', days[1]): (10, 10.2, 9.8, 10, 100), ('A', days[3]): (9, 9, 9, 9, 100),
                ('A', days[4]): (9.1, 9.5, 9, 9.2, 100), ('B', days[1]): (11, 11, 11, 11, 100)}
        result = observation_portfolio(signals, days, quotes, bars)
        self.assertEqual(result['totals']['buy_locked'], 1)
        self.assertEqual(result['totals']['repeated'], 1)
        self.assertEqual(result['totals']['exit_delayed'], 1)
        self.assertAlmostEqual(result['days'][1]['invested_pct'], 20, places=1)
        self.assertEqual([row['positions'] for row in result['days']], [0, 1, 1, 1, 0])

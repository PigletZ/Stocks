import json
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlmodel import SQLModel, Session, create_engine, select

from unittest.mock import patch

with patch.dict(os.environ, {
    'AUTH_USERNAME': 'archive-fixture', 'AUTH_PASSWORD': 'fixture-only', 'AUTH_SECRET': 'fixture-signing-key-' * 3,
}):
    from app.models import (Bar, DataRevision, IndexDaily, ShortTermEvent, Stock, StockAdjustmentFactor, StockDailyQuote,
                            StrategyPortfolioDay, StrategyPortfolioRevision, StrategyPriceLimit, StrategyShortSnapshot,
                            WatchlistItem)
    from app.services.strategy_archive_status import record_attempt, record_unsaved
    from app.services.strategy_discovery import discover
    from app.services.strategy_execution import closing_fill, execution_path, opening_fill
    from app.services.strategy_portfolio_ledger import advance_portfolio, delayed_positions, read_portfolio
    from app.services.strategy_repair_lifecycle import FOLLOW_DAYS, close_repair, compare_fixed_peers, entry_basis
    from app.services.strategy_short_archive import archive_outcomes, archive_short_list
    from app.services.strategy_observation_portfolio import Portfolio, advance_day, observation_portfolio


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
        self.assertAlmostEqual(result[2], (9 * (1 - .00125) / 10.4 - 1) * 100)

    def test_actual_price_limit_blocks_fill_even_when_range_is_nonzero(self):
        limits = (Decimal('11'), Decimal('9'))
        self.assertEqual(opening_fill((11, 11, 10, 10.5, 100), (10.5, 100, 1), Decimal('10'), limits),
                         ('locked', None))
        self.assertEqual(closing_fill((9.5, 10, 9, 9, 100), (9, 100, 1), Decimal('10'), limits),
                         ('exit_locked', None))

    def test_continuous_ledger_keeps_prior_day_and_open_position(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine)
        days = [date(2026, 12, i) for i in (4, 7, 8)]
        now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
        code = '600001'

        def calendar(start, end):
            return [day for day in days if start <= day <= end], now

        with Session(engine) as session:
            session.add(StrategyShortSnapshot(trade_date=days[0], payload_json='{"items":[{"code":"600001"}]}'))
            for day in days[:2]:
                session.add(StockDailyQuote(stock_code=code, trade_date=day, close=10, amount=100))
                session.add(StockAdjustmentFactor(stock_code=code, trade_date=day, factor='1'))
                session.add(Bar(stock_code=code, timestamp=datetime.combine(day, datetime.min.time()), interval='1d',
                                open=10, close=10, low=9.9, high=10.1, volume=100))
            session.commit()
            self.assertEqual(advance_portfolio.__wrapped__(session, now=now, calendar=calendar), 2)
            first = session.get(StrategyPortfolioDay, days[1]).payload_json
            session.add(StockDailyQuote(stock_code=code, trade_date=days[2], close=11, amount=100))
            session.add(StockAdjustmentFactor(stock_code=code, trade_date=days[2], factor='1'))
            session.commit()
            self.assertEqual(advance_portfolio.__wrapped__(session, now=now, calendar=calendar), 1)
            latest = read_portfolio(session, days[2], 1)
            self.assertEqual(latest['started_on'], str(days[0]))
            self.assertEqual(latest['days'][0]['positions'], 1)
            self.assertGreater(latest['days'][0]['equity'], 1)
            self.assertEqual(session.get(StrategyPortfolioDay, days[1]).payload_json, first)

    def test_delayed_bar_and_limit_revise_dependent_days_and_keep_originals(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine)
        days = [date(2026, 12, i) for i in (4, 7, 8)]
        now = datetime(2026, 12, 8, 13, tzinfo=timezone.utc)
        codes = [f'60000{i}' for i in range(1, 7)]
        late = codes[-1]

        def calendar(start, end):
            return [day for day in days if start <= day <= end], now

        def bar(code):
            return Bar(stock_code=code, timestamp=datetime(2026, 12, 7), interval='1d',
                       open=10, close=10, low=9.9, high=10.1, volume=100)

        with Session(engine) as session:
            session.add(StrategyShortSnapshot(trade_date=days[0], payload_json=json.dumps(
                {'items': [{'code': code} for code in codes]})))
            for i, day in enumerate(days):
                for code in codes:
                    session.add(StockDailyQuote(stock_code=code, trade_date=day, close=10 + (i == 2), amount=100))
                    session.add(StockAdjustmentFactor(stock_code=code, trade_date=day, factor='1'))
                for code, initial in (('000001', 3000), ('399001', 12000)):
                    value = initial * (1 + .01 * i)
                    session.add(IndexDaily(code=code, name=code, trade_date=day, open=value, high=value, low=value,
                                           close=value, volume=1, amount=1, change=0, change_pct=0))
            for code in codes[:-1]:
                session.add(bar(code))
                session.add(StrategyPriceLimit(trade_date=days[1], stock_code=code, upper_price='11', lower_price='9'))
            session.commit()
            advance = advance_portfolio.__wrapped__
            self.assertEqual(advance(session, now=now, calendar=calendar), 3)
            original = session.get(StrategyPortfolioDay, days[1]).payload_json
            report = read_portfolio(session, days[-1], 30)
            self.assertEqual(report['first_pending'], str(days[1]))
            self.assertEqual(report['days'][1]['buys'], 5)
            self.assertEqual(report['comparison']['rank6_10']['days'][1]['buys'], 0)
            self.assertAlmostEqual(report['comparison']['benchmark']['net_return_pct'], 2)
            self.assertEqual(advance(session, now=now, calendar=calendar), 0)

            session.add(bar(late))
            session.add(StrategyPriceLimit(trade_date=days[1], stock_code=late, upper_price='11', lower_price='9'))
            session.commit()
            self.assertEqual(advance(session, now=now + timedelta(minutes=1), calendar=calendar), 2)
            report = read_portfolio(session, days[-1], 30)
            self.assertIsNone(report['first_pending'])
            self.assertEqual(report['comparison']['rank6_10']['days'][-1]['positions'], 1)
            self.assertGreater(report['comparison']['rank6_10']['days'][-1]['equity'], 1)
            self.assertEqual(report['days'][1]['revisions'][0]['reason'], 'data_rechecked')
            self.assertEqual(report['days'][2]['revisions'][0]['reason'], 'earlier_day_rechecked')
            self.assertEqual(session.get(StrategyPortfolioRevision, (days[1], 1)).payload_json, original)
            fixed_at = now + timedelta(minutes=2)
            self.assertEqual(advance(session, now=fixed_at, calendar=calendar), 0)

            close = session.exec(select(StockDailyQuote).where(StockDailyQuote.stock_code == late,
                                                               StockDailyQuote.trade_date == days[2])).one()
            close.close = 12
            revision = DataRevision(source='stock_quotes', subject=late, business_date=days[2],
                                    before_json='{"close":11}', after_json='{"close":12}',
                                    captured_at=fixed_at.replace(tzinfo=None))
            session.add(revision)
            session.add(DataRevision(source='stock_quotes', subject='600099', business_date=days[1],
                                     before_json='{"close":10}', after_json='{"close":11}',
                                     captured_at=fixed_at.replace(tzinfo=None)))
            session.commit()
            self.assertEqual(advance(session, now=fixed_at + timedelta(seconds=1), calendar=calendar), 1)
            updated = read_portfolio(session, days[-1], 30)
            self.assertEqual(updated['days'][-1]['source_revisions'], [revision.id])
            self.assertEqual(updated['days'][-1]['revisions'][0]['reason'], 'source_corrected')
            self.assertGreater(updated['comparison']['rank6_10']['net_return_pct'], report['comparison']['rank6_10']['net_return_pct'])
            self.assertEqual(advance(session, now=fixed_at + timedelta(seconds=2), calendar=calendar), 0)

    def test_confirmed_halt_does_not_leave_a_missing_fill(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine)
        days = [date(2026, 12, i) for i in (7, 8)]
        now = datetime(2026, 12, 8, 13, tzinfo=timezone.utc)
        with Session(engine) as session:
            session.add(StrategyShortSnapshot(trade_date=days[0], payload_json='{"items":[{"code":"600001"}]}'))
            # Use an already recorded first day and a separate liquid stock to measure market coverage.
            for day in days:
                session.add(StockDailyQuote(stock_code='600002', trade_date=day, close=10, amount=100))
                for code in ('000001', '399001'):
                    session.add(IndexDaily(code=code, name=code, trade_date=day, open=100, high=100, low=100,
                                           close=100, volume=1, amount=1, change=0, change_pct=0))
            session.commit()
            advance_portfolio.__wrapped__(session, now=now, calendar=lambda start, end: (days, now),
                                          read_suspensions=lambda day: {'600001'})
            report = read_portfolio(session, days[-1], 10)
            self.assertIsNone(report['first_pending'])
            self.assertEqual(report['days'][-1]['events'][0]['action'], 'buy_suspended')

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

    def test_expired_position_reports_weight_and_original_mark_through_a_halt(self):
        days = [date(2026, 12, i) for i in (7, 8, 9, 10, 11)]
        portfolio = Portfolio()
        prices = {'A': {days[0]: (10, 100, 1), days[1]: (10, 100, 1), days[2]: (10.2, 100, 1),
                        days[-1]: (9.5, 100, 1)}}
        bars = {('A', days[1]): (10, 10.1, 9.9, 10, 100), ('A', days[-1]): (9.6, 9.7, 9.5, 9.5, 100)}
        limits = {('A', days[1]): (Decimal('11'), Decimal('9'))}
        for index, day in enumerate(days[:4]):
            previous = days[index - 1] if index else None
            result = advance_day(portfolio, day, previous, ['A'] if index == 1 else [],
                                 prices, bars, limits, {'A'} if index == 3 else set())
        restored = Portfolio.restore(portfolio.dump())
        record = delayed_positions({'state': restored.dump(), 'daily': result})[0]
        self.assertEqual(record['reason'], 'exit_suspended')
        self.assertEqual(record['sessions'], 1)
        self.assertEqual(record['mark_on'], str(days[2]))
        self.assertAlmostEqual(record['mark_price'], 10.2)
        self.assertAlmostEqual(record['weight_pct'], result['invested_pct'])
        next_day = advance_day(restored, days[4], days[3], [], prices, bars, limits, {'A'})
        self.assertEqual(delayed_positions({'state': restored.dump(), 'daily': next_day})[0]['sessions'], 2)
        resumed = Portfolio.restore(portfolio.dump())
        next_day = advance_day(resumed, days[4], days[3], [], prices, bars, limits)
        self.assertEqual(delayed_positions({'state': resumed.dump(), 'daily': next_day}), [])

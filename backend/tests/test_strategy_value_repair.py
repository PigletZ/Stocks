import json
import os
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from sqlmodel import SQLModel, Session, create_engine

with patch.dict(os.environ, {
    'AUTH_USERNAME': 'repair-fixture', 'AUTH_PASSWORD': 'fixture-only', 'AUTH_SECRET': 'fixture-signing-key-' * 3,
}):
    from app.models import Bar, StockAdjustmentFactor, StockDailyQuote, StrategyPriceLimit, StrategyValueSnapshot
    from app.services import strategy_value_advice as advice, strategy_value_repair as repair


class ValueRepairTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        SQLModel.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(engine.dispose)
        self.addCleanup(self.session.close)
        self.days = [date(2026, 11, day) for day in (23, 24, 25, 26, 27)]
        self.period = date(2026, 9, 30)
        self.code = '600001'
        self.peers = [f'60000{i}' for i in range(2, 8)]
        self.paths = {peer: dict.fromkeys(self.days, 10) for peer in self.peers}
        self.paths[self.code] = dict(zip(self.days, (10, 10.3, 10.6, 11.2, 11.5)))

    def company(self, price):
        return {'code': self.code, 'name': '修复样本', 'industry': '食品', 'normalized_pe': price,
                'discount': 1 - price / 14, 'cash_coverage': 1.2, 'adjusted_ttm': 100}

    def basis(self, pe, profit=100, peer=14):
        return {self.code: ['食品', profit, pe], **{code: ['食品', 100, peer] for code in self.peers}}

    def save(self, day, *, basis, track, items=()):
        saved = self.session.get(StrategyValueSnapshot, day) or StrategyValueSnapshot(trade_date=day, payload_json='{}')
        saved.payload_json = json.dumps({
            'date': str(day), 'report_period': str(self.period), 'items': list(items),
            'valuation_basis': basis, 'repair': track,
        })
        self.session.add(saved)
        self.session.commit()

    def seed_lookback(self):
        for pos, day in enumerate(self.days[:3]):
            row = self.company(self.paths[self.code][day])
            tracking = {
                'ready': False,
                'items': [],
                'entries': {self.code: {'name': row['name'], 'industry': row['industry'], 'entered_on': str(self.days[0])}},
            }
            self.save(day, basis=self.basis(row['normalized_pe']), track=tracking, items=[row])

    def test_first_signal_and_next_day_confirmation_after_leaving_value_list(self):
        self.seed_lookback()
        with patch.object(repair, 'adjusted_paths', return_value=self.paths):
            row = self.company(11.2)
            # The 20% threshold is not part of the repair confirmation.
            initial = repair.build_repair(self.session, self.days[:4], self.period, [], {self.code: row}, self.basis(11.2))
            signal = initial['items'][0]
            self.assertEqual(signal['status'], 'started')
            self.assertEqual(signal['first_signal'], str(self.days[3]))
            self.assertEqual(signal['entered_on'], str(self.days[0]))
            self.assertFalse(signal['in_value_list'])
            self.assertEqual(signal['evidence']['peer_pe_before'], 14)
            self.assertEqual(signal['evidence']['peer_pe_now'], 14)
            self.save(self.days[3], basis=self.basis(11.2), track=initial)
            now = repair.build_repair(self.session, self.days, self.period, [],
                                      {self.code: self.company(11.5)}, self.basis(11.5))
        confirmed = now['items'][0]
        self.assertEqual(confirmed['first_signal'], str(self.days[3]))
        self.assertEqual(confirmed['confirmed_on'], str(self.days[4]))

    def test_peer_decline_and_profit_decline_do_not_start_signal(self):
        self.seed_lookback()
        self.paths[self.code] = dict.fromkeys(self.days, 10)
        with patch.object(repair, 'adjusted_paths', return_value=self.paths):
            low_peers = repair.build_repair(self.session, self.days[:4], self.period, [], {self.code: self.company(10)},
                                            self.basis(10, peer=12))
            low_profit = repair.build_repair(self.session, self.days[:4], self.period, [], {}, self.basis(12, profit=80))
        self.assertEqual(low_peers['items'][0]['risk'], 'peer_decline')
        self.assertEqual(low_profit['items'][0]['risk'], 'fundamentals')
        self.assertTrue(all(not event['first_signal'] for event in [*low_peers['items'], *low_profit['items']]))

    def test_missing_adjusted_prices_and_snapshots_produce_no_signal(self):
        with patch.object(repair, 'adjusted_paths', return_value={}) as prices:
            for _ in range(2):
                output = repair.build_repair(self.session, self.days[:4], self.period, [],
                                             {self.code: self.company(11.2)}, self.basis(11.2))
                self.assertEqual(output['items'], [])
                if not prices.called:
                    self.assertFalse(output['ready'])
                    self.seed_lookback()
                else:
                    self.assertTrue(output['ready'])

    def test_outcomes_use_frozen_peer_group_and_wait_for_maturity(self):
        day = self.days[0]
        days = [day + timedelta(days=i) for i in range(21)]
        event = {'code': self.code, 'first_signal': str(day), 'control': self.peers[:3]}
        self.save(day, track={'items': [event]}, basis=self.basis(10))
        paths = {code: dict.fromkeys(days, 10) for code in [*self.peers, self.code]}
        paths[self.code][days[3]] = 8
        paths[self.code][days[-1]] = 11
        for code in (self.code, *self.peers[:3]):
            for current in (day, days[1], days[-1]):
                price = paths[code][current]
                self.session.add(StockDailyQuote(stock_code=code, trade_date=current, close=price, amount=100))
                self.session.add(StockAdjustmentFactor(stock_code=code, trade_date=current, factor='1'))
                if current != day:
                    opened = 10.5 if code == self.code and current == days[1] else price
                    self.session.add(Bar(stock_code=code, timestamp=datetime.combine(current, datetime.min.time()),
                                         interval='1d', open=opened, close=price, high=max(opened, price),
                                         low=min(opened, price), volume=100))
                    self.session.add(StrategyPriceLimit(stock_code=code, trade_date=current, upper_price='12', lower_price='9'))
        self.session.commit()
        with patch.object(repair.EtfService, 'cached_trade_dates', return_value=(days, None)), \
                patch.object(repair, 'adjusted_paths', return_value=paths):
            matured, pending = repair.repair_outcomes(self.session, days[-1])
        self.assertEqual(matured['samples'], 1)
        self.assertAlmostEqual(matured['average_excess'], .1)
        self.assertAlmostEqual(matured['average_drawdown'], -.2)
        self.assertEqual(pending['pending'], 1)
        filled = matured['execution']['started']
        self.assertEqual(filled['ready'], 1)
        fee = .99875 / 1.00125
        self.assertAlmostEqual(filled['average_net_return'], (11 / 10.5) * fee - 1)
        self.assertAlmostEqual(filled['average_peer_return'], fee - 1)
        self.assertAlmostEqual(filled['average_excess'], (11 / 10.5 - 1) * fee)
        self.assertEqual(pending['execution']['started']['pending'], 1)

    def test_advice_reuses_exact_evidence_and_needs_current_rule_for_high_priority(self):
        day = self.days[0]
        company = self.company(10)
        self.save(day, basis={}, items=[company], track={'ready': False, 'items': []})
        response = {'verdict': 'support', 'supporting_evidence': [{'text': '核对折价', 'evidence_ids': ['valuation']}]}
        with patch.object(advice, 'request_evidence_review', return_value=response) as generate:
            self.assertIsNone(advice.advice_response(self.session, day, self.code)['result'])
            first = advice.advice_response(self.session, day, self.code, generate=True)
            again = advice.advice_response(self.session, day, self.code, generate=True)
            self.assertEqual(first, again)
            self.assertEqual(first['priority'], 'watch')
            generate.assert_called_once()
            self.save(day, basis={}, items=[self.company(11)], track={'ready': False, 'items': []})
            self.assertIsNone(advice.advice_response(self.session, day, self.code)['result'])
            self.assertIsNone(advice.advice_response(self.session, day, '600999'))

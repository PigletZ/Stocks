import json
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from sqlalchemy.exc import IntegrityError
from sqlmodel import SQLModel, Session, create_engine

with patch.dict(os.environ, {
    'AUTH_USERNAME': 'strategy-fixture',
    'AUTH_PASSWORD': 'fixture-only',
    'AUTH_SECRET': 'strategy-fixture-signing-key-' * 3,
}):
    from app.models import IndexDaily, Stock, StockAdjustmentFactor, StockDailyQuote, StrategyUniverseDay
    from app.services import strategy_calibration as calibration
    from app.services.strategy_discovery import diagnose, discover
    from app.services.strategy_rules import DEFAULT_RULES, as_of, install_history, parameters, timeline, version_view


def observation(excess, count=8, drawdown=-1, *, front=None):
    execution = calibration.empty_execution()
    execution.update(simulated=count, open_sum=count * excess, drawdown_sum=count * drawdown)
    row = {'picked': count, 'observed': count, 'sum_excess': 25 * count, 'execution': execution}
    if count > 5:
        row['top5'] = observation(front if front is not None else excess, 5, drawdown)
    return row


class StrategyCalibrationTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        SQLModel.metadata.create_all(engine)
        install_history(engine)
        install_history(engine)
        self.session = Session(engine)
        self.addCleanup(engine.dispose)
        self.addCleanup(self.session.close)
        self.now = datetime(2026, 12, 3, 6, tzinfo=timezone.utc)
        self.today = date(2026, 12, 3)
        self.days = [self.today + timedelta(days=i) for i in range(-82, 6)
                     if (self.today + timedelta(days=i)).weekday() < 5]
        self.options = calibration.adjacent_options(parameters(DEFAULT_RULES))

    def calendar(self, start, end):
        return [day for day in self.days if start <= day <= end], self.now

    def test_training_selects_one_option_before_validation_and_requires_enough_days(self):
        training = [[observation(0), observation(.6), observation(.4)]] * 10
        holdout = [[observation(0), observation(-.3), observation(1)]] * 5
        selected, _, status = calibration.evaluate_options(training, holdout, self.options[:3])
        self.assertEqual(selected['parameters'], self.options[1])
        self.assertEqual(status, 'observing_negative')
        self.assertEqual(selected['validation']['improvement_pct'], -.3)
        self.assertEqual(calibration.evaluate_options(training, holdout[:4], self.options[:3])[2], 'validation_missing')
        self.assertEqual(calibration.evaluate_options(training[:6], holdout, self.options[:3])[2], 'training_weak')
        held_up = [[observation(0), observation(.4), observation(1)]] * 5
        self.assertEqual(calibration.evaluate_options(training, held_up, self.options[:3])[2], 'recommended')
        riskier = [[observation(0), observation(.4, drawdown=-2.1), observation(1)]] * 5
        self.assertEqual(calibration.evaluate_options(training, riskier, self.options[:3])[2], 'validation_weak')
        worse_ranks = [[observation(0), observation(.5, front=-.2), observation(1)]] * 5
        self.assertEqual(calibration.evaluate_options(training, worse_ranks, self.options[:3])[2], 'top5_weak')

    def test_price_and_index_outcome_keep_the_fixed_three_session_horizon(self):
        days = self.days[:41]
        signal = days[20]
        end = days[23]
        self.session.add(Stock(code='600186', exchange='SH', name='*ST测试', list_date=date(2018, 1, 1)))
        self.session.add(StrategyUniverseDay(trade_date=signal, payload_json=json.dumps({'members': {'600186': 'SH'}})))
        for day in days:
            close = 10.175 if day == signal else 5.291 if day >= end else 10
            factor = 2 if day >= end else 1
            amount = 180_000_000 if day == signal else 100_000_000
            self.session.add(StockDailyQuote(stock_code='600186', trade_date=day, close=close, amount=amount))
            self.session.add(StockAdjustmentFactor(stock_code='600186', trade_date=day, factor=str(factor)))
        for day, close in ((signal, 100), (end, 101)):
            self.session.add(IndexDaily(code='000001', name='上证指数', trade_date=day,
                                        open=close, close=close, high=close, low=close,
                                        volume=1, amount=1, change=0, change_pct=0))
        self.session.commit()
        groups, valid = calibration.sample_signals(self.session, days, [20], self.options)
        self.assertEqual(valid, {20})
        self.assertEqual(groups[20][0]['picked'], 0)
        self.assertEqual(groups[20][1]['observed'], 1)
        self.assertAlmostEqual(groups[20][1]['sum_excess'], 3)
        self.assertEqual(groups[20][1]['top5']['picked'], 1)
        self.assertEqual(groups[20][1]['execution']['unavailable'], 1)
        groups, valid = calibration.sample_signals(self.session, days, [21], self.options)
        self.assertFalse(valid)
        self.assertEqual(groups[21][1]['picked'], 0)

    def test_mature_windows_and_automatic_version_retain_history_after_rollback(self):
        closed = [day for day in self.days if day < self.today]
        self.session.add(StockDailyQuote(stock_code='600186', trade_date=closed[-1], close=10, amount=1))
        self.session.commit()
        index_data = {(code, day): 100 for code in ('000001', '399001') for day in closed}
        result = [observation(0), observation(.5)] + [observation(0)] * (len(self.options) - 2)

        def sample(session, days, positions, options):
            self.assertEqual(len(days), 41)
            self.assertEqual(days[-1], closed[-1])
            self.assertLess(positions[9] + calibration.HORIZON, positions[10])
            self.assertEqual(positions[-1] + calibration.HORIZON, len(days) - 1)
            return {i: result for i in positions}, set(positions)

        late_indices = {key: value for key, value in index_data.items() if key[1] in closed[-8:]}
        with patch.object(calibration, '_index_prices', return_value=late_indices), \
                patch.object(calibration, 'sample_signals', side_effect=sample):
            missing = calibration.calculate(self.session, now=self.now, calendar=self.calendar)
            self.assertEqual(missing['status'], 'index_missing')
            self.assertEqual(missing['training']['covered_days'], 10)
            self.assertEqual(missing['training']['index_days'], 0)
            self.assertEqual(missing['holdout']['index_days'], 5)

        with patch.object(calibration, '_index_prices', return_value=index_data), \
                patch.object(calibration, 'sample_signals', side_effect=sample) as sampled:
            report = calibration.calculate(self.session, now=self.now, calendar=self.calendar)
            self.assertEqual(report['status'], 'recommended')
            self.assertEqual(timeline(self.session), [])
            scheduled = calibration.schedule_adjustment(self.session, report, now=self.now, calendar=self.calendar)
            self.assertEqual(scheduled['scheduled_version'], 2)
            effective = date.fromisoformat(scheduled['effective_on'])
            self.assertEqual(effective, self.today + timedelta(days=1))
            retry = calibration.schedule_adjustment(self.session, report, now=self.now, calendar=self.calendar)
            self.assertIn('schedule_issue', retry)
            self.assertEqual(len(timeline(self.session)), 1)
            self.assertEqual(version_view(as_of(timeline(self.session), self.today))['version'], 1)
            self.assertEqual(version_view(as_of(timeline(self.session), effective))['parameters']['min_change_pct'], 1.5)
            later = self.now + timedelta(days=1)
            rolled_back = calibration.rollback(self.session, 1, now=later, calendar=self.calendar)
            self.assertEqual(rolled_back['version'], 3)
            self.assertEqual(version_view(as_of(timeline(self.session), effective))['version'], 2)
            self.assertEqual(version_view(timeline(self.session)[0])['parameters'], parameters(DEFAULT_RULES))
            unchanged = calibration.calculate(self.session, now=later, calendar=self.calendar)
            self.assertEqual(unchanged['status'], 'waiting_new_samples')
            sampled.assert_called_once()
        with self.assertRaises(IntegrityError):
            self.session.connection().exec_driver_sql('DELETE FROM strategy_rule_version')
        self.session.rollback()
        self.assertEqual(len(timeline(self.session)), 2)

    def test_candidate_and_diagnosis_use_rules_for_the_selected_day(self):
        days = [day for day in self.days if day <= self.today + timedelta(days=1)][-23:]
        signal, following = days[-3:-1]
        self.session.add(Stock(code='600186', exchange='SH', name='莲花控股', list_date=date(2018, 1, 1)))
        for day, price in zip(days, [10] * 20 + [10.175, 10.36, 10.36]):
            self.session.add(StockDailyQuote(stock_code='600186', trade_date=day, close=price,
                                             amount=200_000_000 if day >= signal else 100_000_000))
            self.session.add(StockAdjustmentFactor(stock_code='600186', trade_date=day, factor='1'))
        self.session.commit()
        began = datetime.combine(signal, datetime.min.time(), tzinfo=timezone.utc)
        report = {'base_id': 0, 'status': 'recommended', 'basis': 'next_open_net', 'generated_at': began.isoformat(),
                  'selected': {'parameters': self.options[1]}, 'holdout': {'end': str(days[15])}}
        calibration.schedule_adjustment(self.session, report, now=began, calendar=self.calendar)
        after_close = datetime.combine(following, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=8)
        for day, expected_state, version in ((signal, 'near', 1), (following, 'candidate', 2)):
            details = diagnose(self.session, '600186', day, now=after_close, calendar=self.calendar)
            self.assertEqual(details['history'][0]['state'], expected_state)
            self.assertEqual(details['history'][0]['rule_version'], version)
            view = 'near' if expected_state == 'near' else 'candidate'
            listing = discover(self.session, day, now=after_close, calendar=self.calendar, view=view)
            self.assertEqual(listing['rule_version'], version)
            self.assertEqual([row['code'] for row in listing['items']], ['600186'])

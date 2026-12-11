import json
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pandas as pd
from sqlmodel import SQLModel, Session, create_engine, select

with patch.dict(os.environ, {
    'AUTH_USERNAME': 'value-fixture', 'AUTH_PASSWORD': 'fixture-only', 'AUTH_SECRET': 'fixture-signing-key-' * 3,
}):
    from app.models import DataRevision, FinBalance, FinCashflow, FinIncome, Stock, StockDailyQuote, StrategyValueSnapshot
    from app.services import strategy_value as value
    from app.services.strategy_value_diagnosis import diagnose_value
    from app.services.strategy_value_versions import snapshot_record


class ValueSnapshotTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        SQLModel.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(engine.dispose)
        self.addCleanup(self.session.close)
        self.today = date(2026, 12, 3)
        self.period = date(2026, 9, 30)
        self.codes = [f'6000{index:02}' for index in range(1, 9)]

    def seed(self):
        for index, code in enumerate(self.codes):
            self.session.add(Stock(code=code, name=f'Value {index + 1}', exchange='SH', industry='食品', list_date=date(2015, 1, 1)))
            cap = [900, 800, 2200, 2200, 2200, 2200, 2200, 1050][index] * 1e6
            self.session.add(StockDailyQuote(stock_code=code, trade_date=self.today, close=10, amount=100_000_000,
                                             total_mv=cap, pe_ttm=cap / 130_000_000))
            for period in value.required_periods(self.period):
                announced = period + timedelta(days=25)
                fields = {'report_type': '1', 'total_profit': 160_000_000}
                if index == 7 and period == self.period:
                    fields['fv_value_chg_gain'] = 65_000_000
                self.session.add(FinIncome(stock_code=code, end_date=period, f_ann_date=announced,
                                           n_income_attr_p=110_000_000, data_json=json.dumps(fields)))
                self.session.add(FinCashflow(stock_code=code, end_date=period, f_ann_date=announced,
                                             n_cashflow_act=150_000_000,
                                             data_json=json.dumps({'report_type': 1, 'c_pay_acq_const_fiolta': 30_000_000})))
            self.session.add(FinBalance(stock_code=code, end_date=self.period, f_ann_date=self.period + timedelta(days=25),
                                        total_assets=700_000_000, total_liab=220_000_000,
                                        total_hldr_eqy_exc_min_int=480_000_000, data_json='{"report_type":"1"}'))
        self.session.commit()

    def indicators(self, *, period, fields):
        earnings = {'20231231': 90, '20241231': 100, '20251231': 102, '20250930': 75, '20260930': 103}
        announced = date.fromisoformat(f'{period[:4]}-{period[4:6]}-{period[6:]}') + timedelta(days=25)
        base = [{'ts_code': code + '.SH', 'end_date': period, 'ann_date': announced.strftime('%Y%m%d'),
                 'profit_dedt': earnings[period] * 1e6, 'update_flag': '1'} for code in self.codes]
        return pd.DataFrame([*base, {**base[0], 'ann_date': '20261204', 'profit_dedt': 999e6}])

    def test_new_scheduled_snapshot_observes_profit_change_and_reuses_fetch_for_prior_close(self):
        self.seed()
        tomorrow = self.today + timedelta(days=1)
        for quote in self.session.exec(select(StockDailyQuote)).all():
            self.session.add(StockDailyQuote(**{**quote.model_dump(exclude={'id'}), 'trade_date': tomorrow}))
        self.session.commit()

        def corrected(*, period, fields):
            frame = self.indicators(period=period, fields=fields)
            if period == '20260930':
                frame.loc[frame['ts_code'] == self.codes[1] + '.SH', 'profit_dedt'] = 102e6
            return frame

        generate = value.generate_value_snapshot.__wrapped__
        current = datetime(2026, 12, 3, 13, 30, tzinfo=timezone.utc)
        with patch.object(value, 'utc_now', return_value=current) as clock, \
                patch.object(value, '_selection') as dates, patch.object(value, 'TushareClient') as source:
            upstream = source.return_value.fina_indicator_vip
            upstream.side_effect = self.indicators
            dates.return_value = ({'status':'ready','date':str(self.today),'latest_closed':str(self.today)}, [self.today])
            generate(self.session, catch_up=True)
            original = snapshot_record(self.session, self.today, 1).payload_json
            self.assertFalse(self.session.exec(select(DataRevision)).all())
            self.assertEqual(upstream.call_count, 5)

            upstream.side_effect = corrected
            clock.return_value = current + timedelta(days=1)
            dates.return_value = ({'status':'ready','date':str(tomorrow),'latest_closed':str(tomorrow)}, [self.today, tomorrow])
            generate(self.session, catch_up=True)
            self.assertEqual(upstream.call_count, 10)
            change = self.session.exec(select(DataRevision)).one()
            self.assertEqual((change.source, change.subject, change.business_date),
                             ('financial_adjusted_profit', self.codes[1], self.period))
            self.assertEqual(json.loads(change.before_json)['profit_dedt'], 103e6)
            self.assertEqual(json.loads(change.after_json)['profit_dedt'], 102e6)
            self.assertEqual(snapshot_record(self.session, self.today, 1).payload_json, original)
            latest = snapshot_record(self.session, self.today)
            self.assertEqual(latest.version, 2)
            revised = next(row for row in json.loads(latest.payload_json)['items'] if row['code'] == self.codes[1])
            self.assertEqual(revised['adjusted_ttm'], 129e6)
            generate(self.session, catch_up=True)
            self.assertEqual(upstream.call_count, 10)

    def test_value_snapshot_uses_one_close_and_preserves_results_if_refresh_fails(self):
        self.seed()
        generate = value.generate_value_snapshot.__wrapped__
        now = datetime(2026, 12, 3, 8, tzinfo=timezone.utc)
        self.assertEqual(value.read_value_snapshot(self.session, None, 1)['status'], 'snapshot_missing')
        with patch('app.services.strategy_discovery.utc_now', return_value=now), \
                patch('app.services.strategy_discovery.EtfService.cached_trade_dates', return_value=([self.today], now)), \
                patch.object(value, 'TushareClient') as source:
            source.return_value.fina_indicator_vip.side_effect = self.indicators
            result = generate(self.session)
            self.assertEqual(source.return_value.fina_indicator_vip.call_count, 5)
            self.assertEqual(result['coverage']['qualified'], 2)
            self.assertEqual(result['coverage']['rejected']['earnings_quality'], 1)
            self.assertNotIn('signal_rule_version', result)
            self.assertEqual(result['items'][1]['adjusted_ttm'], 130_000_000)
            self.assertEqual(result['items'][1]['normalized_pe'], 9)
            self.assertNotIn('momentum', result['items'][0])
            self.assertEqual(result, generate(self.session))
            self.assertEqual(source.return_value.fina_indicator_vip.call_count, 5)
            source.return_value.fina_indicator_vip.side_effect = lambda **_: pd.DataFrame()
            with self.assertRaisesRegex(ValueError, '覆盖不足'):
                generate(self.session, refresh=True)
        res = value.read_value_snapshot(self.session, self.today, 1)
        self.assertEqual([item['code'] for item in res['items']], ['600002', '600001'])
        self.assertEqual(value.read_value_snapshot(self.session, self.today - timedelta(days=1), 1)['status'], 'snapshot_missing')
        rejected = diagnose_value(self.session, self.codes[-1], self.today)
        self.assertFalse(rejected['listed'])
        self.assertTrue(rejected['exact'])
        self.assertEqual(rejected['reason'], 'earnings_quality')
        self.assertFalse(rejected['checks'][5]['passed'])

        row = self.session.get(StrategyValueSnapshot, self.today)
        result['signal_rule_version'] = 1
        result['coverage']['signal_covered'] = 2
        result['items'][0]['momentum'] = {'state': 'candidate'}
        result.pop('diagnostic')
        row.payload_json = json.dumps(result)
        self.session.add(row)
        self.session.commit()
        legacy = value.read_value_snapshot(self.session, self.today, 1)
        self.assertEqual(legacy['items'][0]['code'], '600002')
        self.assertNotIn('signal_rule_version', legacy)
        self.assertNotIn('signal_covered', legacy['coverage'])
        self.assertNotIn('momentum', legacy['items'][0])
        self.assertEqual(json.loads(row.payload_json)['items'][0]['momentum']['state'], 'candidate')
        self.assertFalse(diagnose_value(self.session, self.codes[0], self.today)['exact'])
        self.assertTrue(diagnose_value(self.session, self.codes[0], self.today)['listed'])

    def test_report_windows_switch_at_the_annual_report(self):
        annual = date(2026, 12, 31)
        self.assertEqual(value.required_periods(annual), [date(2024, 12, 31), date(2025, 12, 31), annual])
        self.assertEqual(value.trailing({annual: 10}, annual), 10)
        quarterly = date(2027, 3, 31)
        self.assertEqual(value.trailing({annual: 10, date(2026, 3, 31): 2, quarterly: 4}, quarterly), 12)

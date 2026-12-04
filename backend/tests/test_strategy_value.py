import json
import os
import unittest
from datetime import date, timedelta
from unittest.mock import patch

import pandas as pd
from sqlmodel import SQLModel, Session, create_engine

with patch.dict(os.environ, {
    'AUTH_USERNAME': 'value-fixture', 'AUTH_PASSWORD': 'fixture-only', 'AUTH_SECRET': 'fixture-signing-key-' * 3,
}):
    from app.models import FinBalance, FinCashflow, FinIncome, Stock, StockAdjustmentFactor, StockDailyQuote
    from app.services import strategy_value as value


class ValueSnapshotTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        SQLModel.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(engine.dispose)
        self.addCleanup(self.session.close)
        self.today = date(2026, 12, 3)
        self.period = date(2026, 9, 30)
        self.days = [self.today - timedelta(days=i) for i in range(45, -1, -1)
                     if (self.today - timedelta(days=i)).weekday() < 5][-25:]
        self.codes = [f'6000{index:02}' for index in range(1, 9)]

    def seed(self):
        for index, code in enumerate(self.codes):
            self.session.add(Stock(code=code, name=f'Value {index + 1}', exchange='SH', industry='食品', list_date=date(2015, 1, 1)))
            for j, day in enumerate(self.days):
                price, amount = 10, 100_000_000
                if index == 0 and day == self.today:
                    price, amount = 10.3, 175_000_000
                if index == 1 and j >= len(self.days) - 2:
                    price, amount = (10.3, 170_000_000) if day != self.today else (10.25, 110_000_000)
                cap = [900, 800, 2200, 2200, 2200, 2200, 2200, 1050][index] * 1e6
                self.session.add(StockDailyQuote(stock_code=code, trade_date=day, close=price, amount=amount,
                                                 total_mv=cap, pe_ttm=cap / 130_000_000))
                self.session.add(StockAdjustmentFactor(stock_code=code, trade_date=day, factor='1'))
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

    def test_completed_snapshot_preserves_same_date_results_and_both_sort_orders(self):
        self.seed()
        generate = value.generate_value_snapshot.__wrapped__
        selection = {'status': 'ready', 'date': str(self.today), 'latest_closed': str(self.today)}
        self.assertEqual(value.read_value_snapshot(self.session, None, 'value', 'signal', 1)['status'], 'snapshot_missing')
        with patch.object(value, '_selection', return_value=(selection, self.days)), patch.object(value, 'TushareClient') as source:
            source.return_value.fina_indicator_vip.side_effect = self.indicators
            result = generate(self.session)
            self.assertEqual(source.return_value.fina_indicator_vip.call_count, 5)
            self.assertEqual(result['coverage']['qualified'], 2)
            self.assertEqual(result['coverage']['rejected']['earnings_quality'], 1)
            self.assertEqual(result['coverage']['signal_covered'], 2)
            self.assertEqual(result['counts'], {'recent_holding': 1, 'candidate': 1})
            self.assertEqual(result['items'][1]['adjusted_ttm'], 130_000_000)
            self.assertEqual(result['items'][1]['normalized_pe'], 9)
            self.assertEqual(result['items'][0]['momentum']['date'], str(self.days[-2]))
            self.assertEqual(result, generate(self.session))
            self.assertEqual(source.return_value.fina_indicator_vip.call_count, 5)
            source.return_value.fina_indicator_vip.side_effect = lambda **_: pd.DataFrame()
            with self.assertRaisesRegex(ValueError, '覆盖不足'):
                generate(self.session, refresh=True)
        for mode, order, codes in [('value', 'signal', ['600002', '600001']),
                                   ('combined', 'signal', ['600001', '600002']),
                                   ('combined', 'value', ['600002', '600001'])]:
            res = value.read_value_snapshot(self.session, self.today, mode, order, 1)
            self.assertEqual([item['code'] for item in res['items']], codes)
        self.assertEqual(value.read_value_snapshot(self.session, self.days[-2], 'value', 'signal', 1)['status'], 'snapshot_missing')

    def test_report_windows_switch_at_the_annual_report(self):
        annual = date(2026, 12, 31)
        self.assertEqual(value.required_periods(annual), [date(2024, 12, 31), date(2025, 12, 31), annual])
        self.assertEqual(value.trailing({annual: 10}, annual), 10)
        quarterly = date(2027, 3, 31)
        self.assertEqual(value.trailing({annual: 10, date(2026, 3, 31): 2, quarterly: 4}, quarterly), 12)

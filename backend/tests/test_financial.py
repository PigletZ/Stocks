import os
import json
import unittest
from datetime import date
from unittest.mock import patch

with patch.dict(os.environ, {
    "AUTH_USERNAME": "test-user", "AUTH_PASSWORD": "test-password-only",
    "AUTH_SECRET": "test-signing-key-only-" * 3,
}):
    from app.services.financial_service import FinancialService
    from app.models import FinIncome, FinCashflow, FinBalance, Stock
    from sqlmodel import Session, SQLModel, create_engine, select
    import pandas as pd


class FinancialTests(unittest.TestCase):
    def test_loss_transition_states(self):
        cases = [(10, -20, "扭亏为盈"), (-10, -20, "亏损收窄"),
                 (-30, -20, "亏损扩大"), (-10, 20, "由盈转亏"),
                 (10, None, "缺少同期数据"), (None, 20, "数据缺失")]
        for current, base, expected in cases:
            with self.subTest(current=current, base=base):
                self.assertEqual(FinancialService._profit_state(current, base), expected)

    def test_nonpositive_profit_does_not_make_negative_cashflow_look_good(self):
        d = date(2026, 9, 30)
        inc = FinIncome(stock_code="000001", end_date=d, n_income_attr_p=-10, data_json='{"report_type":"1"}')
        cash = FinCashflow(stock_code="000001", end_date=d, n_cashflow_act=-20, data_json='{"report_type":"1"}')
        metric = FinancialService()._build_metrics({d: inc}, {}, {d: cash}, [d])[d.isoformat()]
        self.assertIsNone(metric["ncf_ratio"])

    def test_turnaround_retains_uncomparable_percentage_and_explains_state(self):
        now, before = date(2026, 9, 30), date(2025, 9, 30)
        income = {now: FinIncome(stock_code="000001", end_date=now, n_income_attr_p=10, data_json='{"report_type":"1"}'),
                  before: FinIncome(stock_code="000001", end_date=before, n_income_attr_p=-20, data_json='{"report_type":"1"}')}
        metric = FinancialService()._build_metrics(income, {}, {}, [now])[now.isoformat()]
        self.assertIsNone(metric["net_profit_yoy"])
        self.assertEqual(metric["net_profit_state"], "扭亏为盈")

    def test_missing_radar_dimensions_are_not_zero_scores(self):
        result = FinancialService._build_radar([("000001", "Example", {})])
        self.assertTrue(all(v is None for v in result["series"][0]["values"]))

    @staticmethod
    def income(end, revenue, profit, code="600001", report_type="1"):
        return FinIncome(stock_code=code, end_date=date.fromisoformat(end), total_revenue=revenue,
            revenue=revenue, operate_cost=revenue * .6, n_income_attr_p=profit,
            data_json=json.dumps({"report_type": report_type}))

    def test_quarter_flows_recompute_margins_and_keep_balance_snapshot(self):
        end, previous = date(2026, 9, 30), date(2026, 6, 30)
        income = {end: self.income(end.isoformat(), 500, 80), previous: self.income(previous.isoformat(), 300, 30),
            date(2025, 9, 30): self.income("2025-09-30", 400, 50), date(2025, 6, 30): self.income("2025-06-30", 300, 30)}
        balances = {p: FinBalance(stock_code="600001", end_date=p, total_assets=1000 if p == end else 800,
            total_liab=300, total_hldr_eqy_exc_min_int=500, data_json='{"report_type":"1"}') for p in (end, previous)}
        cash = {p: FinCashflow(stock_code="600001", end_date=p, n_cashflow_act=v, data_json='{"report_type":"1"}') for p, v in ((end, 90), (previous, 10))}
        m = FinancialService()._build_metrics(income, balances, cash, [end], basis="quarter")[end.isoformat()]
        self.assertEqual(m["revenue"], 200)
        self.assertEqual(m["net_profit"], 50)
        self.assertEqual(m["net_margin"], .25)
        self.assertEqual(m["ncf"], 80)
        self.assertEqual(m["debt_ratio"], .3)
        self.assertAlmostEqual(m["revenue_yoy"], 1)
        self.assertAlmostEqual(m["net_profit_yoy"], 1.5)
        self.assertAlmostEqual(m["asset_turnover"], 200 / 900)
        self.assertIsNone(m["roe_annualized"])
        # 原始累计数据不被拆分操作修改。
        self.assertEqual(income[end].n_income_attr_p, 80)

    def test_q1_qoq_uses_previous_year_q4_and_annual_report_requires_q3(self):
        income = {date.fromisoformat(p): self.income(p, r, n) for p, r, n in (
            ("2026-03-31", 120, 20), ("2025-12-31", 400, 40), ("2025-09-30", 300, 50))}
        service = FinancialService()
        m = service._build_metrics(income, {}, {}, [date(2026, 3, 31)], basis="quarter")["2026-03-31"]
        self.assertEqual(m["revenue"], 120)
        self.assertAlmostEqual(m["revenue_qoq"], .2)
        self.assertIsNone(m["net_profit_qoq"])
        self.assertEqual(m["net_profit_qoq_state"], "扭亏为盈")
        q4 = service._build_metrics(income, {}, {}, [date(2025, 12, 31)], basis="quarter")["2025-12-31"]
        self.assertEqual(q4["net_profit"], -10)

    def test_missing_exact_previous_quarter_leaves_flow_blank_but_not_balance(self):
        end = date(2026, 9, 30)
        income = {end: self.income(end.isoformat(), 400, 30), date(2026, 3, 31): self.income("2026-03-31", 100, 10)}
        balance = {end: FinBalance(stock_code="600001", end_date=end, total_assets=100, total_liab=40, data_json='{"report_type":"1"}')}
        m = FinancialService()._build_metrics(income, balance, {}, [end], basis="quarter")[end.isoformat()]
        self.assertIsNone(m["revenue"])
        self.assertEqual(m["debt_ratio"], .4)
        self.assertTrue(any("2026-06-30" in note for note in m["data_notes"]))

    def test_single_quarter_parent_and_unknown_types_cannot_be_subtracted(self):
        end, previous = date(2026, 6, 30), date(2026, 3, 31)
        for report_type in ("2", "3", "5", "6", None):
            income = {end: self.income(end.isoformat(), 200, 30, report_type=report_type), previous: self.income(previous.isoformat(), 100, 10)}
            m = FinancialService()._build_metrics(income, {}, {}, [end], basis="quarter")[end.isoformat()]
            self.assertIsNone(m["net_profit"])
            self.assertTrue(any("口径" in note for note in m["data_notes"]))

    def test_dedupe_does_not_fallback_to_single_quarter_or_parent(self):
        service = FinancialService()
        for report_type in ("2", "6", "5"):
            frame = pd.DataFrame([{"end_date": "20260930", "report_type": report_type, "revenue": 100}])
            self.assertEqual(service._dedupe(frame), [])
        self.assertEqual(service._dedupe(pd.DataFrame([{"end_date": "20260930", "revenue": 100}])), [])
        frame = pd.DataFrame([{"end_date": "20260930", "report_type": "4", "revenue": 100}])
        self.assertEqual(len(service._dedupe(frame)), 1)

    def test_missing_opening_balance_does_not_make_quarter_turnover_from_closing_only(self):
        end = date(2026, 3, 31)
        income = {end: self.income(end.isoformat(), 100, 20)}
        balance = {end: FinBalance(stock_code="600001", end_date=end, total_assets=200, total_hldr_eqy_exc_min_int=-30, data_json='{"report_type":"1"}')}
        m = FinancialService()._build_metrics(income, balance, {}, [end], basis="quarter")[end.isoformat()]
        self.assertIsNone(m["asset_turnover"])
        self.assertIsNone(m["roe"])

    def test_peers_use_same_period_industry_and_basis_with_visible_sample_coverage(self):
        engine = create_engine("sqlite://")
        SQLModel.metadata.create_all(engine)
        try:
            with Session(engine) as session:
                for i in range(9):
                    code = str(600000 + i)
                    session.add(Stock(code=code, name=code, exchange="SH", industry="设备" if i < 8 else "其他", list_date=date(2026, 10, 1) if i == 7 else None))
                    if i == 6:
                        continue  # 股票池有记录、财报没有缓存。
                    for p, r, n in (("2026-03-31", 100, 10), ("2026-06-30", 300, 50), ("2025-03-31", 100, 10), ("2025-06-30", 200, 30)):
                        session.add(self.income(p, r, n, code=code))
                session.commit()
                service = FinancialService()
                with patch.object(service, "ensure_fresh") as refresh:
                    result = service.get_compare(["600000"], session)
                refresh.assert_called_once_with(["600000"], session)
                stock = result["stocks"][0]
                peer = stock["quarter_peers_by_period"]["2026-06-30"]
                self.assertEqual(peer["pool"], 6)
                self.assertEqual(peer["cached"], 5)
                self.assertEqual(peer["metrics"]["revenue_yoy"]["samples"], 5)
                self.assertEqual(peer["metrics"]["revenue_yoy"]["median"], 1)
                self.assertEqual(stock["peers_by_period"]["2026-06-30"]["metrics"]["revenue_yoy"]["median"], .5)
                session.delete(session.exec(select(FinIncome).where(FinIncome.stock_code == "600005", FinIncome.end_date == date(2026, 6, 30))).one())
                session.commit()
                service._attach_peers([stock], session)
                self.assertEqual(stock["quarter_peers_by_period"]["2026-06-30"]["metrics"]["revenue_yoy"]["samples"], 4)
                self.assertIsNone(stock["quarter_peers_by_period"]["2026-06-30"]["metrics"]["revenue_yoy"]["median"])
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""财务分析服务：三大报表拉取入库、派生指标计算、亮点/风险标签、雷达归一化。

设计文档：docs/financial-analysis.md
- 公告日 2024-01-01 起拉取（覆盖 2023 年报起的报告期，供同比/期初计算）
- 展示范围：2025-01-01 起的报告期（今年 + 去年）
- 轻量校验：每次分析每股 1 次 income 查询，有新公告才三表全量回源
"""
import json
import logging
import time
from datetime import date, datetime
from statistics import median
from types import SimpleNamespace
from typing import Dict, List, Optional, Tuple

import pandas as pd
from .tushare_client import TushareClient
from sqlmodel import Session, select
from sqlalchemy import case, func

from ..config import settings
from ..models import FinBalance, FinCashflow, FinIncome, Stock
from .financial_fields import FIELD_MAPS

logger = logging.getLogger(__name__)

# 公告日拉取起点：覆盖 2023 年报起的报告期（同比与平均余额需要上一年数据）
FETCH_START_ANN = "20240101"
# 展示起点：今年和去年
DISPLAY_START = date(2025, 1, 1)

# 模型字段 ← Tushare 字段 的差异映射（其余同名字段直接取）
FIELD_ALIAS = {
    "income": {"operate_cost": "oper_cost"},
    "balance": {},
    "cashflow": {},
}

# 各表需要建列的字段（data_json 之外的列）
COLUMN_FIELDS = {
    "income": ["total_revenue", "revenue", "operate_cost", "n_income_attr_p", "basic_eps"],
    "balance": [
        "total_assets", "total_liab", "total_hldr_eqy_inc_min_int",
        "total_hldr_eqy_exc_min_int", "total_cur_assets", "total_cur_liab",
        "money_cap", "inventories", "accounts_receiv", "goodwill",
    ],
    "cashflow": ["n_cashflow_act", "n_cashflow_inv_act", "n_cash_flows_fnc_act", "free_cashflow"],
}

MODELS = {"income": FinIncome, "balance": FinBalance, "cashflow": FinCashflow}
APIS = {"income": "income", "balance": "balancesheet", "cashflow": "cashflow"}


class FinancialService:
    """财务分析数据服务"""

    def __init__(self):
        self._tushare_pro = None
        self.refresh_warnings = {}

    def _get_tushare_pro(self):
        """使用 Tushare token 初始化 Pro 接口（懒加载）"""
        if self._tushare_pro is None:
            token = settings.tushare_token
            if not token:
                raise RuntimeError("Tushare token 未配置，请检查 /etc/kimi/stocks/base.conf 中的 [tushare]")
            self._tushare_pro = TushareClient(token)
        return self._tushare_pro

    @staticmethod
    def _code_to_ts_code(code: str) -> Optional[str]:
        """将纯数字代码转换为 Tushare ts_code"""
        if code.startswith(("6", "90")):
            return f"{code}.SH"
        if code.startswith(("0", "2", "3")):
            return f"{code}.SZ"
        if code.startswith(("4", "8", "920")):
            return f"{code}.BJ"
        return None

    @staticmethod
    def _to_date(value) -> Optional[date]:
        if value is None or (isinstance(value, float) and pd.isna(value)) or pd.isna(value):
            return None
        s = str(value).strip()
        if not s:
            return None
        try:
            return datetime.strptime(s[:8], "%Y%m%d").date()
        except Exception:
            return None

    @staticmethod
    def _to_float(value) -> Optional[float]:
        if value is None or pd.isna(value):
            return None
        try:
            return float(value)
        except Exception:
            return None

    # ---------- 数据拉取与入库 ----------

    def _fetch_statement(self, ts_code: str, stmt_type: str) -> pd.DataFrame:
        """按公告日区间拉取单只股票某张报表"""
        pro = self._get_tushare_pro()
        today = date.today().strftime("%Y%m%d")
        df = getattr(pro, APIS[stmt_type])(
            ts_code=ts_code, start_date=FETCH_START_ANN, end_date=today
        )
        time.sleep(0.15)
        return df if df is not None else pd.DataFrame()

    def _dedupe(self, df: pd.DataFrame) -> List[dict]:
        """同一报告期多行时去重：优先合并报表(report_type=1)，再取最新公告日。

        返回 [{end_date, f_ann_date, fields: {原始字段: 值}}]，按报告期升序。
        """
        if df.empty:
            return []
        df = df.copy()
        df["_end"] = df["end_date"].apply(self._to_date)
        df["_fann"] = df["f_ann_date"].apply(self._to_date) if "f_ann_date" in df else None
        if "ann_date" in df:
            df["_fann"] = df["_fann"].where(df["_fann"].notna(), df["ann_date"].apply(self._to_date))
        df = df[df["_end"].notna()]
        result = []
        for end, grp in df.groupby("_end"):
            # 单季、母公司及调整前报表不能冒充累计合并报表。
            if "report_type" not in grp.columns:
                continue
            types = pd.to_numeric(grp["report_type"], errors="coerce")
            cand = grp[types == 1]
            if cand.empty:
                cand = grp[types == 4]
            if cand.empty:
                continue
            if "_fann" in cand.columns and cand["_fann"].notna().any():
                cand = cand.sort_values("_fann", na_position="first")
            row = cand.iloc[-1]
            fields = {}
            for col in df.columns:
                if col.startswith("_"):
                    continue
                v = row[col]
                if pd.isna(v):
                    continue
                if isinstance(v, (int, float)):
                    fields[col] = float(v)
                else:
                    fields[col] = str(v)
            result.append({
                "end_date": end,
                "f_ann_date": row["_fann"] if pd.notna(row["_fann"]) else None,
                "fields": fields,
            })
        result.sort(key=lambda x: x["end_date"])
        return result

    def _upsert_rows(self, stmt_type: str, code: str, rows: List[dict], session: Session, commit: bool = True) -> int:
        """原子 upsert（ON CONFLICT DO UPDATE），避免并发/重复写入撞唯一约束"""
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert

        model = MODELS[stmt_type]
        alias = FIELD_ALIAS[stmt_type]
        now = datetime.utcnow()
        values = []
        for item in rows:
            f = item["fields"]
            record = {
                "stock_code": code,
                "end_date": item["end_date"],
                "f_ann_date": item["f_ann_date"],
                "data_json": json.dumps(f, ensure_ascii=False),
                "updated_at": now,
            }
            for col in COLUMN_FIELDS[stmt_type]:
                src = alias.get(col, col)
                record[col] = self._to_float(f.get(src))
            values.append(record)
        if not values:
            return 0
        stmt = sqlite_insert(model).values(values)
        update_cols = {
            c: getattr(stmt.excluded, c)
            for c in ["f_ann_date", "data_json", "updated_at"] + COLUMN_FIELDS[stmt_type]
        }
        stmt = stmt.on_conflict_do_update(
            index_elements=["stock_code", "end_date"], set_=update_cols
        )
        session.execute(stmt)
        if commit:
            session.commit()
            self.refresh_warnings.pop(code, None)
        return len(values)

    def refresh_stock(self, code: str, session: Session, strict: bool = False) -> Dict[str, int]:
        """三表全量回源并入库，返回各表写入条数"""
        ts_code = self._code_to_ts_code(code)
        if not ts_code:
            return {}
        try:
            statements = {}
            for stmt_type in ("income", "balance", "cashflow"):
                df = self._fetch_statement(ts_code, stmt_type)
                rows = self._dedupe(df)
                if not rows:
                    raise RuntimeError(f"{code} {stmt_type} 未返回可验证的财报")
                statements[stmt_type] = rows
            latest_period = statements["income"][-1]["end_date"]
            if any(latest_period not in {row["end_date"] for row in rows} for rows in statements.values()):
                raise RuntimeError(f"{code} 最新报告期的三张财报尚未齐全，保留原缓存")
            counts = {kind: self._upsert_rows(kind, code, rows, session, commit=False)
                      for kind, rows in statements.items()}
            session.commit()
            self.refresh_warnings.pop(code, None)
            return counts
        except Exception:
            session.rollback()
            self.refresh_warnings[code] = "最新披露未能完整核验，当前使用已有财报；缺失项保持空白"
            if strict:
                raise
            logger.exception("三张财报未能完整刷新，已保留原缓存: %s", code)
            return {kind: 0 for kind in ("income", "balance", "cashflow")}

    # ---------- 轻量校验 ----------

    def ensure_fresh(self, codes: List[str], session: Session, strict: bool = False) -> Dict[str, Dict[str, int]]:
        """每股 1 次 income 轻量查询；有新公告则三表全量回源。返回实际刷新的股票及条数。"""
        from ..access import guest_read_only
        if guest_read_only.get():
            self.refresh_warnings.update({code:'访客只读已有财报缓存，未触发回源核验' for code in codes})
            return {}
        refreshed = {}
        pro = self._get_tushare_pro()
        for code in codes:
            self.refresh_warnings.pop(code, None)
            ts_code = self._code_to_ts_code(code)
            if not ts_code:
                continue
            try:
                df = pro.income(ts_code=ts_code)
                time.sleep(0.15)
            except Exception:
                self.refresh_warnings[code] = "数据源校验失败，当前使用已有财报，不能确认已是最新披露"
                if strict:
                    raise
                logger.exception("轻量校验失败，使用本地缓存: %s", code)
                continue
            remote = self._dedupe(df if df is not None else pd.DataFrame())
            if not remote:
                self.refresh_warnings[code] = "接口未返回有效财报，当前使用已有缓存"
                if strict:
                    raise RuntimeError(f"{code} 未返回可验证的利润表")
                continue
            latest = remote[-1]
            period = latest["end_date"]
            cached = [session.exec(select(model).where(model.stock_code == code, model.end_date == period)).first()
                      for model in (FinIncome, FinBalance, FinCashflow)]
            need_refresh = any(row is None for row in cached) or any(
                latest["f_ann_date"] and (row.f_ann_date is None or latest["f_ann_date"] > row.f_ann_date)
                for row in cached if row is not None)
            need_refresh = need_refresh or any(not self._is_cumulative(row) for row in cached if row is not None)
            if need_refresh:
                counts = self.refresh_stock(code, session, strict=strict)
                if any(counts.values()):
                    refreshed[code] = counts
        return refreshed

    # ---------- 派生指标 ----------

    @staticmethod
    def _load_rows(session: Session, model, code: str) -> Dict[date, object]:
        """读取某股票某表全部缓存行，{报告期: 行}"""
        rows = session.exec(
            select(model).where(model.stock_code == code).order_by(model.end_date)
        ).all()
        return {r.end_date: r for r in rows}

    @staticmethod
    def _safe_div(a: Optional[float], b: Optional[float]) -> Optional[float]:
        if a is None or b is None or b <= 0:
            return None
        return a / b

    @staticmethod
    def _yoy(cur: Optional[float], base: Optional[float]) -> Optional[float]:
        """同比（小数），base<=0 时不可比（如亏损转盈），返回 None"""
        if cur is None or base is None or base <= 0:
            return None
        return cur / base - 1

    @staticmethod
    def _profit_state(cur, base):
        if cur is None:
            return "数据缺失"
        if base is None:
            return "缺少同期数据"
        if base < 0:
            return "扭亏为盈" if cur > 0 else "亏损收窄" if cur > base else "亏损扩大" if cur < base else "亏损持平"
        if base == 0:
            return "由盈亏平衡转为盈利" if cur > 0 else "由盈亏平衡转为亏损" if cur < 0 else "盈亏平衡"
        if cur < 0:
            return "由盈转亏"
        return "利润增长" if cur > base else "利润下降" if cur < base else "利润持平"

    @staticmethod
    def _prev_year_end(end: date) -> Optional[date]:
        """上一年度期末（用于平均余额的期初取值）"""
        try:
            return date(end.year - 1, 12, 31)
        except Exception:
            return None

    @staticmethod
    def _annualize_factor(end: date) -> float:
        """累计值年化系数：Q1×4，中报×2，Q3×4/3，年报×1"""
        return {3: 4.0, 6: 2.0, 9: 4.0 / 3.0, 12: 1.0}.get(end.month, 1.0)

    @staticmethod
    def _report_type(row):
        if row is None:
            return None
        try:
            value = getattr(row, "report_type", None)
            if value is None:
                value = json.loads(row.data_json or "{}").get("report_type")
            return float(value)
        except (ValueError, TypeError, AttributeError):
            return None

    @classmethod
    def _is_cumulative(cls, row):
        return cls._report_type(row) in (1, 4)

    @staticmethod
    def _previous_quarter(end):
        return {3: date(end.year - 1, 12, 31), 6: date(end.year, 3, 31),
                9: date(end.year, 6, 30), 12: date(end.year, 9, 30)}.get(end.month)

    def _flows(self, rows, end, fields, basis):
        row = rows.get(end)
        if row is None:
            return None, "缺少本期报表"
        if not self._is_cumulative(row):
            return None, "无法确认累计合并报表口径"
        if end not in (date(end.year, 3, 31), date(end.year, 6, 30), date(end.year, 9, 30), date(end.year, 12, 31)):
            return None, "报告期不是标准季末"
        if basis == "cumulative" or end.month == 3:
            return row, None
        previous_end = self._previous_quarter(end)
        previous = rows.get(previous_end)
        if previous is None:
            return None, "缺少 %s 累计报表，无法拆分单季" % previous_end.isoformat()
        if not self._is_cumulative(previous):
            return None, "前一期无法确认累计合并口径，无法拆分单季"
        values = {}
        for field in fields:
            current, before = getattr(row, field, None), getattr(previous, field, None)
            values[field] = current - before if current is not None and before is not None else None
        return SimpleNamespace(**values), None

    def _build_metrics(
        self,
        income: Dict[date, FinIncome],
        balance: Dict[date, FinBalance],
        cashflow: Dict[date, FinCashflow],
        display_periods: List[date],
        basis: str = "cumulative",
    ) -> Dict[str, dict]:
        """按展示期计算派生指标，{报告期字符串: 指标dict}"""
        result = {}
        for end in display_periods:
            if end not in income and end not in balance and end not in cashflow:
                continue
            inc, income_note = self._flows(income, end, COLUMN_FIELDS["income"], basis)
            cf, cash_note = self._flows(cashflow, end, COLUMN_FIELDS["cashflow"], basis)
            raw_bal = balance.get(end)
            bal = raw_bal if self._is_cumulative(raw_bal) else None
            ly_end = date(end.year - 1, end.month, end.day)
            inc_ly, ly_note = self._flows(income, ly_end, COLUMN_FIELDS["income"], basis)
            opening_end = self._previous_quarter(end) if basis == "quarter" else self._prev_year_end(end)
            bal_py = balance.get(opening_end)
            if not self._is_cumulative(bal_py):
                bal_py = None

            revenue = inc.revenue if inc else None
            total_revenue = inc.total_revenue if inc else None
            operate_cost = inc.operate_cost if inc else None
            net_profit = inc.n_income_attr_p if inc else None
            equity = bal.total_hldr_eqy_exc_min_int if bal else None
            ncf = cf.n_cashflow_act if cf else None

            gross_margin = self._safe_div(
                (revenue - operate_cost) if revenue is not None and operate_cost is not None else None,
                revenue,
            )
            net_margin = self._safe_div(net_profit, total_revenue)
            roe = self._safe_div(net_profit, equity)
            factor = self._annualize_factor(end)
            # 单季不做简单年化，避免季节性经营被放大为全年能力。
            roe_ann = roe * factor if roe is not None and basis == "cumulative" else None
            debt_ratio = self._safe_div(bal.total_liab, bal.total_assets) if bal else None
            current_ratio = (
                self._safe_div(bal.total_cur_assets, bal.total_cur_liab) if bal else None
            )
            ncf_ratio = self._safe_div(ncf, net_profit) if ncf is not None and net_profit is not None and net_profit > 0 else None

            def _avg(cur_v, py_v):
                if cur_v is None:
                    return None
                return (cur_v + py_v) / 2 if py_v is not None else (None if basis == "quarter" else cur_v)

            inv_avg = _avg(bal.inventories if bal else None, bal_py.inventories if bal_py else None)
            ar_avg = _avg(
                bal.accounts_receiv if bal else None, bal_py.accounts_receiv if bal_py else None
            )
            ta_avg = _avg(bal.total_assets if bal else None, bal_py.total_assets if bal_py else None)

            gm_ly = None
            if inc_ly and inc_ly.revenue and inc_ly.operate_cost is not None:
                gm_ly = self._safe_div(inc_ly.revenue - inc_ly.operate_cost, inc_ly.revenue)

            prev_inc, _ = self._flows(income, self._previous_quarter(end), COLUMN_FIELDS["income"], "quarter") if basis == "quarter" else (None, None)
            prev_profit = prev_inc.n_income_attr_p if prev_inc else None
            notes = [label + note for label, note in (("利润表：", income_note), ("现金流量表：", cash_note), ("去年同期利润表：", ly_note)) if note]
            if raw_bal is None or bal is None:
                notes.append("资产负债表：缺少可验证的本期期末合并报表")

            result[end.isoformat()] = {
                "revenue": total_revenue,
                "revenue_yoy": self._yoy(total_revenue, inc_ly.total_revenue if inc_ly else None),
                "net_profit": net_profit,
                "net_profit_yoy": self._yoy(net_profit, inc_ly.n_income_attr_p if inc_ly else None),
                "net_profit_state": self._profit_state(net_profit, inc_ly.n_income_attr_p if inc_ly else None),
                "revenue_qoq": self._yoy(total_revenue, prev_inc.total_revenue if prev_inc else None),
                "net_profit_qoq": self._yoy(net_profit, prev_profit),
                "net_profit_qoq_state": self._profit_state(net_profit, prev_profit),
                "data_notes": notes,
                "gross_margin": gross_margin,
                "gross_margin_ly": gm_ly,
                "net_margin": net_margin,
                "roe": roe,
                "roe_annualized": roe_ann,
                "debt_ratio": debt_ratio,
                "current_ratio": current_ratio,
                "ncf": ncf,
                "ncf_ratio": ncf_ratio,
                "inv_turnover": self._safe_div(operate_cost, inv_avg),
                "ar_turnover": self._safe_div(revenue, ar_avg),
                "asset_turnover": self._safe_div(total_revenue, ta_avg),
                "goodwill_ratio": self._safe_div(
                    bal.goodwill if bal else None, equity
                ) if bal else None,
            }
        return result

    # ---------- 亮点 / 风险标签 ----------

    @staticmethod
    def _build_tags(metrics: Dict[str, dict], display_periods: List[date]) -> List[dict]:
        """按最新展示期指标生成亮点/风险标签（docs/financial-analysis.md §5.3）"""
        if not display_periods:
            return []
        latest_key = display_periods[-1].isoformat()
        m = metrics.get(latest_key)
        if not m:
            return []
        tags = []

        def good(label):
            tags.append({"type": "good", "label": label})

        def risk(label):
            tags.append({"type": "risk", "label": label})

        rev_yoy, np_yoy = m.get("revenue_yoy"), m.get("net_profit_yoy")
        roe_ann, dr = m.get("roe_annualized"), m.get("debt_ratio")
        ncf, ncf_ratio = m.get("ncf"), m.get("ncf_ratio")
        gm, gm_ly = m.get("gross_margin"), m.get("gross_margin_ly")
        gw = m.get("goodwill_ratio")

        if rev_yoy is not None and np_yoy is not None:
            if rev_yoy > 0 and np_yoy > 0:
                good("营收净利双增")
            if rev_yoy > 0 and np_yoy <= 0:
                risk("增收不增利")
            if rev_yoy < 0 or np_yoy < 0:
                risk("业绩下滑")
        if (rev_yoy is not None and rev_yoy > 0.15) or (np_yoy is not None and np_yoy > 0.15):
            good("高增长")
        if roe_ann is not None and roe_ann > 0.15:
            # 连续两期高 ROE 标注"连续"
            prev_high = False
            if len(display_periods) >= 2:
                prev = metrics.get(display_periods[-2].isoformat())
                prev_high = bool(prev and prev.get("roe_annualized") and prev["roe_annualized"] > 0.15)
            good("连续高ROE" if prev_high else "高ROE")
        if ncf is not None:
            if ncf > 0 and ncf_ratio is not None and ncf_ratio >= 0.8:
                good("现金流充沛")
            if ncf < 0:
                risk("经营现金流为负")
        if ncf_ratio is not None and m.get("net_profit") and m["net_profit"] > 0 and ncf_ratio < 0.5:
            risk("利润含金量低")
        if dr is not None:
            if dr < 0.40:
                good("低负债")
            if dr > 0.70:
                risk("高负债")
        if gw is not None and gw > 0.30:
            risk("高商誉")
        if gm is not None and gm_ly is not None and gm < gm_ly:
            risk("毛利率下滑")
        return tags

    # ---------- 雷达图归一化 ----------

    @staticmethod
    def _build_radar(stocks_metrics: List[Tuple[str, str, dict]]) -> dict:
        """跨股 Min-Max 归一化（0~100），输入 [(code, name, 最新期指标)]"""
        groups = {
            "盈利能力": ["gross_margin", "net_margin", "roe_annualized"],
            "成长能力": ["revenue_yoy", "net_profit_yoy"],
            "偿债能力": ["debt_ratio", "current_ratio"],
            "现金流质量": ["ncf_ratio"],
            "运营效率": ["inv_turnover", "ar_turnover", "asset_turnover"],
        }
        n = len(stocks_metrics)
        # 逐指标跨股归一化
        norm = {}  # {metric: [per-stock value]}
        metrics_used = {m for ms in groups.values() for m in ms}
        for metric in metrics_used:
            vals = [s[2].get(metric) for s in stocks_metrics]
            valid = [v for v in vals if v is not None]
            if not valid:
                norm[metric] = [None] * n
                continue
            lo, hi = min(valid), max(valid)
            col = []
            for v in vals:
                if v is None:
                    col.append(None)
                elif hi == lo:
                    col.append(50.0)
                else:
                    col.append((v - lo) / (hi - lo) * 100)
            norm[metric] = col
        # 偿债维度中资产负债率为反向指标（越低越好），取 100 - x
        if norm.get("debt_ratio"):
            norm["debt_ratio"] = [None if v is None else 100 - v for v in norm["debt_ratio"]]

        series = []
        for i, (code, name, _) in enumerate(stocks_metrics):
            values = []
            for dim, ms in groups.items():
                dim_vals = [norm[m][i] for m in ms if norm.get(m) and norm[m][i] is not None]
                values.append(round(sum(dim_vals) / len(dim_vals), 1) if dim_vals else None)
            series.append({"name": f"{name}({code})", "values": values})
        return {"dims": list(groups.keys()), "series": series}

    # ---------- 对外主接口 ----------

    def get_compare(self, codes: List[str], session: Session) -> dict:
        """对比主接口：轻量校验 + 派生指标 + 标签 + 雷达数据"""
        self.ensure_fresh(codes, session)
        stocks_out = []
        radar_input = []
        for code in codes:
            stock = session.exec(select(Stock).where(Stock.code == code)).first()
            income = self._load_rows(session, FinIncome, code)
            balance = self._load_rows(session, FinBalance, code)
            cashflow = self._load_rows(session, FinCashflow, code)
            all_periods = sorted(set(income) | set(balance) | set(cashflow))
            display_periods = [p for p in all_periods if p >= DISPLAY_START]
            metrics = self._build_metrics(income, balance, cashflow, display_periods)
            quarter_metrics = self._build_metrics(income, balance, cashflow, display_periods, basis="quarter")
            tags = self._build_tags(metrics, display_periods)
            latest_key = display_periods[-1].isoformat() if display_periods else None
            card = {"period": latest_key, **(metrics.get(latest_key) or {})}
            stocks_out.append({
                "code": code,
                "name": stock.name if stock else code,
                "industry": stock.industry if stock else None,
                "periods": [p.isoformat() for p in display_periods],
                "metrics": metrics,
                "quarter_metrics": quarter_metrics,
                "quarter_tags_by_period": {p.isoformat(): self._build_tags(quarter_metrics, [d for d in display_periods if d <= p]) for p in display_periods},
                "card": card,
                "tags": tags,
                "tags_by_period": {p.isoformat(): self._build_tags(metrics, [d for d in display_periods if d <= p]) for p in display_periods},
            })
            if latest_key and metrics.get(latest_key):
                radar_input.append((code, stock.name if stock else code, metrics[latest_key]))
        self._attach_peers(stocks_out, session)
        return {"stocks": stocks_out, "radar": self._build_radar(radar_input),
                "warnings": [f"{code}：{message}" for code, message in self.refresh_warnings.items()]}

    def _attach_peers(self, stocks_out, session):
        """仅查询所选行业的必要利润表列，不补抓全行业、不把缓存样本当全行业。"""
        industries = {s["industry"] for s in stocks_out if s["industry"]}
        if not industries:
            return
        pool = session.exec(select(Stock).where(Stock.industry.in_(industries))).all()
        codes = [s.code for s in pool]
        periods = sorted({date.fromisoformat(p) for s in stocks_out for p in s["periods"]})
        if not periods or not codes:
            return
        rows = session.exec(select(FinIncome.stock_code, FinIncome.end_date, FinIncome.total_revenue,
            FinIncome.revenue, FinIncome.operate_cost, FinIncome.n_income_attr_p,
            case((func.json_valid(FinIncome.data_json), func.json_extract(FinIncome.data_json, '$.report_type')), else_=None).label('report_type'))
            .join(Stock, Stock.code == FinIncome.stock_code)
            .where(Stock.industry.in_(industries), FinIncome.end_date <= periods[-1],
                   FinIncome.end_date >= date(periods[0].year - 1, 1, 1))).all()
        incomes = {}
        for row in rows:
            incomes.setdefault(row.stock_code, {})[row.end_date] = SimpleNamespace(**row._mapping, basic_eps=None)
        metrics = ("revenue_yoy", "net_profit_yoy", "net_margin")
        for basis, output_key in (("cumulative", "peers_by_period"), ("quarter", "quarter_peers_by_period")):
            # 一次计算，再复用到同一行业内的多只所选股票。
            samples = {code: self._build_metrics(data, {}, {}, periods, basis=basis) for code, data in incomes.items()}
            for stock in stocks_out:
                peers = [s for s in pool if s.industry == stock["industry"] and s.code != stock["code"]]
                context = {}
                for end in stock["periods"]:
                    eligible = [s.code for s in peers if s.list_date is None or s.list_date.isoformat() <= end]
                    cached = sum(self._is_cumulative(incomes.get(code, {}).get(date.fromisoformat(end))) for code in eligible)
                    comparison = {}
                    for key in metrics:
                        values = [samples.get(code, {}).get(end, {}).get(key) for code in eligible]
                        values = [value for value in values if value is not None]
                        comparison[key] = {"samples": len(values), "median": median(values) if len(values) >= 5 else None}
                    context[end] = {"industry": stock["industry"], "pool": len(eligible), "cached": cached, "metrics": comparison}
                stock[output_key] = context

    def get_statements(self, code: str, stmt_type: str, session: Session) -> dict:
        """单股报表原文：全科目 × 展示期，附带同比。

        periods 只含展示期（2025+2026）；同比用上一年同期缓存数据计算。
        """
        model = MODELS[stmt_type]
        field_map = FIELD_MAPS[stmt_type]
        rows = self._load_rows(session, model, code)
        display = sorted(p for p in rows if p >= DISPLAY_START)
        if not display:
            return {"periods": [], "items": []}

        # 解析各期 data_json
        data: Dict[date, dict] = {}
        for p, row in rows.items():
            try:
                data[p] = json.loads(row.data_json) if row.data_json else {}
            except Exception:
                data[p] = {}

        # 收集展示期内出现过的全部字段：映射表内的按映射顺序，其余按名称排后
        used = set()
        for p in display:
            used.update(data[p].keys())
        skip = {"ts_code", "ann_date", "end_date", "f_ann_date", "report_type", "comp_type", "end_type", "update_flag"}
        ordered = [f for f in field_map if f in used and f not in skip]
        ordered += sorted(f for f in used if f not in field_map and f not in skip)

        items = []
        for f in ordered:
            values = []
            yoy = []
            has_value = False
            for p in display:
                v = self._to_float(data[p].get(f))
                values.append(v)
                if v is not None:
                    has_value = True
                ly = date(p.year - 1, p.month, p.day)
                base = self._to_float(data.get(ly, {}).get(f))
                if v is not None and base is not None and base != 0:
                    yoy.append(v / base - 1)
                else:
                    yoy.append(None)
            if not has_value:
                continue  # 全部为空(null)的科目不展示
            items.append({
                "field": f,
                "name": field_map.get(f, f),
                "values": values,
                "yoy": yoy,
            })
        return {"periods": [p.isoformat() for p in display], "items": items}

    # ---------- 亮点 Top100 榜 ----------

    # 最新报告期距今超过该天数视为数据陈旧，不入榜
    STALE_DAYS = 120

    @staticmethod
    def get_highlight_pool(session: Session) -> List[str]:
        """亮点榜股票池：策略统一过滤条件（ST/退市/科创/创业/北交/次新）+ 银行股。"""
        from .stock_filters import apply_base_filters

        all_codes = [s.code for s in session.exec(select(Stock)).all()]
        codes = set(apply_base_filters(all_codes, date.today(), session))
        if not codes:
            return []
        rows = session.exec(select(Stock).where(Stock.code.in_(codes))).all()
        return sorted(
            s.code for s in rows if not (s.industry and "银行" in s.industry)
        )

    def compute_highlight_rank(
        self, session: Session, stat_date: Optional[date] = None, top_n: int = 300
    ) -> int:
        """对股票池批量计算亮点榜并落库（当日整体覆盖），返回入榜数量。

        排序口径（docs/financial-analysis.md §10.5）：
        亮点数降序 → 风险数升序 → ROE(年化)降序 → 营收同比降序。
        落库前 top_n 名（默认 300），前端可选展示前 100/200/300。
        """
        from ..models import FinHighlight

        stat_date = stat_date or date.today()
        pool = self.get_highlight_pool(session)
        scored = []
        for code in pool:
            income = self._load_rows(session, FinIncome, code)
            if not income:
                continue  # 财报尚未入库
            balance = self._load_rows(session, FinBalance, code)
            cashflow = self._load_rows(session, FinCashflow, code)
            all_periods = sorted(set(income) | set(balance) | set(cashflow))
            display_periods = [p for p in all_periods if p >= DISPLAY_START]
            if not display_periods:
                continue
            if (stat_date - display_periods[-1]).days > self.STALE_DAYS:
                continue  # 数据陈旧（长期停牌/异常）
            metrics = self._build_metrics(income, balance, cashflow, display_periods)
            latest = metrics.get(display_periods[-1].isoformat())
            if not latest:
                continue
            tags = self._build_tags(metrics, display_periods)
            scored.append({
                "code": code,
                "tags": tags,
                "good_count": sum(1 for t in tags if t["type"] == "good"),
                "risk_count": sum(1 for t in tags if t["type"] == "risk"),
                "roe": latest.get("roe_annualized"),
                "rev_yoy": latest.get("revenue_yoy"),
                "metrics": {**latest, "period": display_periods[-1].isoformat()},
            })

        def _key(item):
            # None 排最后
            roe = item["roe"] if item["roe"] is not None else -1e9
            rev = item["rev_yoy"] if item["rev_yoy"] is not None else -1e9
            return (-item["good_count"], item["risk_count"], -roe, -rev)

        scored.sort(key=_key)
        top = scored[:top_n]

        # 当日旧榜整体删除后重写（算榜是全量重算，非增量）。
        # 必须用 Core DELETE 立即执行：ORM 的 session.delete() 在 flush 时
        # 可能排在 insert 之后，导致撞 (stat_date, code) 唯一约束
        from sqlalchemy import delete as sql_delete

        session.exec(
            sql_delete(FinHighlight).where(FinHighlight.stat_date == stat_date)
        )
        for i, item in enumerate(top, 1):
            session.add(FinHighlight(
                stat_date=stat_date,
                code=item["code"],
                rank=i,
                good_count=item["good_count"],
                risk_count=item["risk_count"],
                tags_json=json.dumps(item["tags"], ensure_ascii=False),
                metrics_json=json.dumps(item["metrics"], ensure_ascii=False),
            ))
        session.commit()
        return len(top)

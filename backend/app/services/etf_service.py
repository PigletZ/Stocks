from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

import pandas as pd

from ..config import settings
from .etf_cache import EtfFrameCache
from .tushare_client import TushareClient, TushareError
from .runtime_state import get_preferences


# ETF 品类规则：按优先级从高到低匹配，命中即返回
# 规则格式：(关键词列表, 品类名称)
ETF_CATEGORY_RULES: List[tuple] = [
    # 海外宽基
    (["纳斯达克100"], "海外-纳斯达克100"),
    (["纳斯达克"], "海外-纳斯达克"),
    (["标普500"], "海外-标普500"),
    (["标普"], "海外-标普"),
    (["道琼斯"], "海外-道琼斯"),
    (["恒生科技"], "港股-恒生科技"),
    (["恒生"], "港股-恒生"),
    (["港股通"], "港股-港股通"),
    (["日经"], "海外-日经"),
    (["德国"], "海外-德国"),
    (["法国"], "海外-法国"),
    (["英国"], "海外-英国"),
    (["越南"], "海外-越南"),
    (["印度"], "海外-印度"),
    (["韩国"], "海外-韩国"),
    (["东南亚"], "海外-东南亚"),
    # A股宽基
    (["沪深300"], "宽基-沪深300"),
    (["中证500"], "宽基-中证500"),
    (["中证1000"], "宽基-中证1000"),
    (["中证2000"], "宽基-中证2000"),
    (["国证2000"], "宽基-国证2000"),
    (["上证50"], "宽基-上证50"),
    (["科创50"], "宽基-科创50"),
    (["创业板指"], "宽基-创业板指"),
    (["创业板50"], "宽基-创业板50"),
    (["深证100"], "宽基-深证100"),
    (["深证50"], "宽基-深证50"),
    (["中证800"], "宽基-中证800"),
    (["上证指数"], "宽基-上证指数"),
    (["深证成指"], "宽基-深证成指"),
    (["深证综指"], "宽基-深证综指"),
    (["上证180"], "宽基-上证180"),
    (["中证A50"], "宽基-中证A50"),
    (["MSCI"], "宽基-MSCI"),
    # 商品
    (["黄金"], "商品-黄金"),
    (["原油"], "商品-原油"),
    (["豆粕"], "商品-豆粕"),
    (["有色金属"], "商品-有色金属"),
    (["能源化工"], "商品-能源化工"),
    (["白银"], "商品-白银"),
    (["商品"], "商品"),
    # 债券/货币/REITs
    (["国债"], "债券-国债"),
    (["政金债"], "债券-政金债"),
    (["企业债"], "债券-企业债"),
    (["公司债"], "债券-公司债"),
    (["可转债"], "债券-可转债"),
    (["短融"], "债券-短融"),
    (["同业存单"], "货币-同业存单"),
    (["货币"], "货币"),
    (["REITs"], "REITs"),
    # 行业/主题
    (["半导体", "芯片"], "科技-半导体"),
    (["集成电路"], "科技-半导体"),
    (["人工智能", "AI"], "科技-人工智能"),
    (["计算机"], "科技-计算机"),
    (["通信"], "科技-通信"),
    (["5G"], "科技-5G"),
    (["电子"], "科技-电子"),
    (["传媒"], "传媒"),
    (["游戏"], "传媒-游戏"),
    (["影视"], "传媒-影视"),
    (["云计算", "云"], "科技-云计算"),
    (["大数据"], "科技-大数据"),
    (["物联网"], "科技-物联网"),
    (["工业互联网"], "科技-工业互联网"),
    (["机器人"], "制造-机器人"),
    (["机床"], "制造-机床"),
    (["工程机械"], "制造-工程机械"),
    (["电力"], "公用事业-电力"),
    (["电网"], "公用事业-电网"),
    (["环保"], "环保"),
    (["新能源"], "新能源"),
    (["光伏"], "新能源-光伏"),
    (["电池"], "新能源-电池"),
    (["储能"], "新能源-储能"),
    (["锂电"], "新能源-锂电"),
    (["新能源汽车", "新能源车"], "汽车-新能源"),
    (["汽车"], "汽车"),
    (["智能电车"], "汽车-智能电车"),
    (["医药"], "医药"),
    (["医疗"], "医药-医疗"),
    (["生物"], "医药-生物"),
    (["创新药"], "医药-创新药"),
    (["中药"], "医药-中药"),
    (["医疗器械"], "医药-医疗器械"),
    (["疫苗"], "医药-疫苗"),
    (["CXO"], "医药-CXO"),
    (["银行"], "金融-银行"),
    (["证券", "券商"], "金融-券商"),
    (["保险"], "金融-保险"),
    (["金融科技"], "金融-金融科技"),
    (["地产", "房地产"], "房地产"),
    (["基建"], "基建"),
    (["建材"], "建材"),
    (["钢铁"], "周期-钢铁"),
    (["煤炭"], "周期-煤炭"),
    (["石油"], "能源-石油"),
    (["天然气"], "能源-天然气"),
    (["有色"], "周期-有色"),
    (["稀土"], "周期-稀土"),
    (["化工"], "周期-化工"),
    (["农业"], "农业"),
    (["畜牧", "养殖"], "农业-养殖"),
    (["粮食"], "农业-粮食"),
    (["食品饮料"], "消费-食品饮料"),
    (["白酒"], "消费-白酒"),
    (["家电"], "消费-家电"),
    (["旅游"], "消费-旅游"),
    (["消费"], "消费"),
    (["军工", "国防"], "军工"),
    (["航空航天"], "军工-航空航天"),
    (["船舶"], "军工-船舶"),
    (["物流"], "物流"),
    (["红利"], "策略-红利"),
    (["低波动"], "策略-低波动"),
    (["价值"], "策略-价值"),
    (["成长"], "策略-成长"),
    (["质量"], "策略-质量"),
    (["ESG"], "策略-ESG"),
    (["基本面"], "策略-基本面"),
    (["等权"], "策略-等权"),
]


def _extract_category(name: str, benchmark: str) -> str:
    """根据 ETF 名称和跟踪标的提取品类/主题。

    规则基于关键词匹配，无法覆盖全部 ETF，未命中返回"其他"。
    """
    text = f"{name or ''} {benchmark or ''}"
    for keywords, category in sorted(ETF_CATEGORY_RULES, key=lambda rule: max(map(len, rule[0])), reverse=True):
        for kw in keywords:
            if kw.upper() in text.upper():
                if category == "商品-有色金属" and not any(k in text for k in ("期货", "商品")):
                    return "周期-有色"
                return category
    return "其他"


class EtfService:
    """ETF 数据服务"""

    def __init__(self, cache_dir=None):
        self._tushare_pro = None
        self._frame_cache = EtfFrameCache(cache_dir)
        self._cache_fallbacks = {}

    def begin_request(self):
        self._cache_fallbacks = {}

    def cache_fallbacks(self):
        return list(self._cache_fallbacks.values())

    def _cached_frame(self, key, resource, ttl, fetch, normalize, allow_empty=False):
        cached = self._frame_cache.get(key)
        if cached is not None:
            try:
                cached = (cached[0], normalize(cached[1]))
            except (ValueError, KeyError, TypeError):
                cached = None
        from ..access import guest_read_only
        if guest_read_only.get():
            if cached is not None:return cached[1]
            if allow_empty:return pd.DataFrame()
            raise RuntimeError(f'{resource}暂无可用缓存，访客不能触发采集')
        if cached is not None:
            age = (datetime.now(timezone.utc) - cached[0]).total_seconds()
            if 0 <= age < ttl:
                return cached[1]
        try:
            frame = fetch()
            if allow_empty and frame is not None and frame.empty and cached is None:
                return pd.DataFrame()
            frame = normalize(frame)
        except Exception as error:
            if cached is not None:
                self._cache_fallbacks[key] = {"resource": resource, "fetched_at": cached[0].isoformat()}
                return cached[1]
            reason = str(error) if isinstance(error, TushareError) else "接口未返回完整有效的数据"
            raise RuntimeError(f"{resource}获取失败：{reason}；暂无可用缓存，请稍后重试") from None
        self._frame_cache.put(key, frame)
        return frame

    def _get_tushare_pro(self):
        """使用 Tushare token 初始化 Pro 接口"""
        if not hasattr(self, "_tushare_pro") or self._tushare_pro is None:
            token = settings.tushare_token
            if not token:
                raise TushareError("Tushare token 未配置，请检查服务端配置")
            self._tushare_pro = TushareClient(token)
        return self._tushare_pro

    @staticmethod
    def _ts_code_to_code(ts_code: str) -> str:
        """将 Tushare ts_code 转换为纯数字代码"""
        return ts_code.split(".")[0] if ts_code else ""

    def _fetch_trade_dates(self, start: date, end: date) -> List[date]:
        """按年缓存官方日历；仅使用覆盖完整所需区间的缓存。"""
        dates = []
        for year in range(start.year, end.year + 1):
            first, last = max(start, date(year, 1, 1)), min(end, date(year, 12, 31))

            frame = self._cached_frame(
                f"calendar-{year}", f"{year} 年交易日历", get_preferences().calendar_cache_seconds,
                lambda: self._get_tushare_pro().trade_cal(
                    exchange="SSE", start_date=f"{year}0101", end_date=f"{year}1231",
                    fields="exchange,cal_date,is_open"),
                lambda frame: self._normalize_calendar(frame, first, last),
            )
            dates.extend(datetime.strptime(day, "%Y%m%d").date()
                         for day in frame.loc[frame["is_open"] == 1, "cal_date"])
        return sorted(day for day in dates if start <= day <= end)

    @staticmethod
    def _normalize_calendar(frame, first, last):
        if frame is None or frame.empty or not {"cal_date", "is_open"}.issubset(frame.columns):
            raise ValueError("empty calendar")
        frame = frame.copy()
        if "exchange" in frame:
            frame = frame[frame["exchange"] == "SSE"]
        parsed = pd.to_datetime(frame["cal_date"].astype(str), format="%Y%m%d", errors="raise")
        frame["cal_date"] = parsed.dt.strftime("%Y%m%d")
        frame = frame[parsed.dt.year == first.year].copy()
        frame["is_open"] = pd.to_numeric(frame["is_open"], errors="coerce")
        expected = set(pd.date_range(first, last).strftime("%Y%m%d"))
        if (not frame["is_open"].isin([0, 1]).all() or frame["cal_date"].duplicated().any()
                or not expected.issubset(set(frame["cal_date"]))):
            raise ValueError("incomplete calendar")
        return frame[["cal_date", "is_open"]]

    def cached_trade_dates(self, start, end):
        """只读取缓存，不发起网络请求；供系统状态页使用。"""
        dates, fetched = [], []
        for year in range(start.year, end.year + 1):
            cached = self._frame_cache.get(f"calendar-{year}")
            if cached is None:
                return None
            first, last = max(start, date(year, 1, 1)), min(end, date(year, 12, 31))
            try:
                frame = self._normalize_calendar(cached[1], first, last)
            except (ValueError, KeyError, TypeError):
                return None
            dates.extend(datetime.strptime(day, "%Y%m%d").date()
                         for day in frame.loc[frame["is_open"] == 1, "cal_date"])
            fetched.append(cached[0])
        return sorted(day for day in dates if start <= day <= end), min(fetched)

    def _get_previous_trade_date(self, target_date: date) -> Optional[date]:
        """获取 target_date 之前最近的一个交易日"""
        try:
            start = target_date - timedelta(days=14)
            dates = self._fetch_trade_dates(start, target_date)
            for d in reversed(dates):
                if d < target_date:
                    return d
        except Exception:
            pass
        return None

    def _fetch_etf_basic_list(self) -> pd.DataFrame:
        """从 Tushare 获取 ETF 基础列表"""
        def normalize(df):
            if df is None or df.empty or not {"name", "ts_code", "status"}.issubset(df.columns):
                raise ValueError("empty fund basics")
            df = df.copy()
            df = df[df["name"].fillna("").str.upper().str.contains("ETF", regex=False)]
            df = df[df["status"] == "L"]
            df = df[df['ts_code'].astype(str).str.fullmatch(r'\d{6}\.(SH|SZ)')]
            if df.empty:
                raise ValueError("missing listed ETFs")
            df["code"] = df["ts_code"].astype(str).apply(self._ts_code_to_code)
            return df
        return self._cached_frame("basic", "ETF 基础资料", get_preferences().etf_basic_cache_seconds,
                                  lambda: self._get_tushare_pro().fund_basic(market="E"), normalize)

    def _normalize_daily(self, df, target_date):
        import numpy as np
        date_str = target_date.strftime('%Y%m%d')
        if df is None or df.empty or not {'ts_code','trade_date','close','pct_chg','amount'}.issubset(df.columns):
            raise ValueError('empty fund quotes')
        df = df.copy()
        # fund_daily 的部分历史响应混有 .OF 场外基金；明确排除，不能阻断整日场内报价。
        if not df['ts_code'].astype(str).str.fullmatch(r'\d{6}\.(SH|SZ|OF)').all():
            raise ValueError('incorrect fund quote symbol')
        df = df[df['ts_code'].astype(str).str.fullmatch(r'\d{6}\.(SH|SZ)')].copy()
        if df.empty:raise ValueError('no exchange-listed fund quotes')
        if (not df['trade_date'].astype(str).eq(date_str).all() or
                not df['ts_code'].astype(str).str.fullmatch(r'\d{6}\.(SH|SZ)').all() or df['ts_code'].duplicated().any()):
            raise ValueError('incorrect or duplicate fund quote identity')
        for field in ('close','pct_chg','amount'):
            df[field] = pd.to_numeric(df[field],errors='coerce')
            if not np.isfinite(df[field]).all():raise ValueError('nonfinite fund quote')
        if (df['close']<=0).any() or (df['amount']<0).any():raise ValueError('invalid fund price or amount')
        df['code'] = df['ts_code'].str[:6]
        basic = self._frame_cache.get('basic')
        if basic is not None and 'code' in basic[1]:
            members = basic[1]
            if 'list_date' in members:
                listed = pd.to_datetime(members['list_date'],format='%Y%m%d',errors='coerce')
                members = members[listed.isna() | (listed.dt.date<=target_date)]
            expected = set(members['code'].astype(str))
            if len(expected)>=20 and len(expected & set(df['code']))<len(expected)*.9:
                raise ValueError('fund quotes cover less than 90% of cached listed ETF universe')
        return df

    def _fetch_etf_daily_for_date(self, target_date: date, force=False) -> pd.DataFrame:
        """从 Tushare 获取指定交易日的全市场 ETF 日线"""
        date_str = target_date.strftime("%Y%m%d")

        cached = self._frame_cache.get('daily-'+date_str)
        def normalize(df):
            frame = self._normalize_daily(df,target_date)
            if cached is not None and len(frame)<len(cached[1])*.95:
                raise ValueError('fund quote response shrank; retaining previous data')
            return frame
        def fetch():
            pages, seen = [], set()
            for offset in range(0,50000,5000):
                page = self._get_tushare_pro().fund_daily(trade_date=date_str,limit=5000,offset=offset)
                if page is None:raise ValueError('missing quote page')
                if page.empty:return pd.concat(pages,ignore_index=True) if pages else page
                if 'ts_code' not in page or set(page['ts_code']) & seen:raise ValueError('repeated quote page')
                seen.update(page['ts_code']);pages.append(page)
                if len(page)<5000:return pd.concat(pages,ignore_index=True)
            raise ValueError('fund quote pagination limit exceeded')
        return self._cached_frame(f"daily-{date_str}", f"ETF 日线 {target_date.isoformat()}", 0 if force else get_preferences().etf_daily_cache_seconds,
                                  fetch,
                                  normalize, allow_empty=True)

    def _fetch_etf_factors_for_date(self, target_date: date) -> pd.DataFrame:
        from .price_basis import fetch_daily_factors, normalize_factors
        key = 'factor-'+target_date.strftime('%Y%m%d')
        cached = self._frame_cache.get(key)
        def normalize(frame):
            result = normalize_factors(frame, day=target_date)
            if cached and len(result) < len(cached[1])*.95:
                raise ValueError('Incomplete ETF adjustment factors')
            return result
        return self._cached_frame(key, f'ETF 复权因子 {target_date}', get_preferences().etf_daily_cache_seconds,
            lambda: fetch_daily_factors(self._get_tushare_pro(), 'fund_adj', target_date), normalize, allow_empty=True)

    def _get_etf_list_with_cache(self) -> pd.DataFrame:
        """基础资料缓存 1 小时；上游故障时保留成功获取的旧资料。"""
        return self._fetch_etf_basic_list()

    def fetch_etf_list(
        self,
        sort_by: str = "change_pct",
        order: str = "desc",
        offset: int = 0,
        limit: int = 50,
        category: str = "",
    ) -> dict:
        """获取 ETF 列表，支持按品类、涨幅、成交额等排序与分页。

        默认自动回退到最近有数据的交易日。
        """
        target_date = date.today()
        df_daily = self._fetch_etf_daily_for_date(target_date)
        if df_daily is None or df_daily.empty:
            prev_date = self._get_previous_trade_date(target_date)
            if prev_date:
                df_daily = self._fetch_etf_daily_for_date(prev_date)
                if not df_daily.empty:
                    target_date = prev_date

        effective_date = target_date if df_daily is not None and not df_daily.empty else None

        df_basic = self._get_etf_list_with_cache()
        if df_basic.empty or df_daily is None or df_daily.empty:
            return {"total": 0, "items": [], "effective_date": effective_date.isoformat() if effective_date else None}

        # 合并日线数据
        df = df_basic.merge(df_daily, on="code", how="left", suffixes=("", "_daily"))

        # 标准化字段
        df["close"] = pd.to_numeric(df.get("close"), errors="coerce")
        df["pct_chg"] = pd.to_numeric(df.get("pct_chg"), errors="coerce")
        df["amount"] = pd.to_numeric(df.get("amount"), errors="coerce")

        # 提取品类
        df["category"] = df.apply(
            lambda r: _extract_category(str(r.get("name", "")), str(r.get("benchmark", ""))),
            axis=1,
        )

        # 品类筛选
        if category:
            df = df[df["category"].str.contains(category, na=False)]

        # 排序
        valid_sort = {
            "change_pct": "pct_chg",
            "amount": "amount",
            "close": "close",
            "name": "name",
            "category": "category",
        }
        sort_col = valid_sort.get(sort_by, "pct_chg")
        ascending = order.lower() == "asc"
        if sort_col in df.columns:
            df = df.sort_values(sort_col, ascending=ascending, na_position="last")

        total = len(df)
        df = df.iloc[offset : offset + limit]

        items = []
        for _, row in df.iterrows():
            items.append({
                "code": str(row.get("code", "")),
                "name": str(row.get("name", "")),
                "management": str(row.get("management", "")),
                "fund_type": str(row.get("fund_type", "")),
                "benchmark": str(row.get("benchmark", "")),
                "category": str(row.get("category", "")),
                "close": float(row["close"]) if pd.notna(row.get("close")) else None,
                "change_pct": float(row["pct_chg"]) if pd.notna(row.get("pct_chg")) else None,
                "amount": float(row["amount"]) * 1000 if pd.notna(row.get("amount")) else None,
            })

        return {
            "total": total,
            "items": items,
            "effective_date": effective_date.isoformat() if effective_date else None,
        }

    def fetch_etf_categories(self) -> List[str]:
        """获取所有 ETF 品类列表（按出现频次降序）"""
        df_basic = self._get_etf_list_with_cache()
        if df_basic.empty:
            return []

        df_basic = df_basic.copy()
        df_basic["category"] = df_basic.apply(
            lambda r: _extract_category(str(r.get("name", "")), str(r.get("benchmark", ""))),
            axis=1,
        )
        categories = df_basic["category"].value_counts().index.tolist()
        return categories

    def _resolve_effective_date(self, target_date: date) -> Optional[date]:
        """确定有效交易日，当天无数据时回退到上一交易日"""
        df = self._fetch_etf_daily_for_date(target_date)
        if df is not None and not df.empty:
            return target_date
        prev_date = self._get_previous_trade_date(target_date)
        if prev_date:
            df = self._fetch_etf_daily_for_date(prev_date)
            if df is not None and not df.empty:
                return prev_date
        return None

    def _get_lookback_trade_dates(
        self,
        effective_date: date,
        windows: List[int],
    ) -> Dict[int, Optional[date]]:
        """根据交易日历，计算 effective_date 前推 N 个交易日的日期"""
        dates = self._fetch_trade_dates(
            effective_date - timedelta(days=60), effective_date
        )
        if effective_date not in dates:
            return {w: None for w in windows}

        idx = dates.index(effective_date)
        return {w: dates[idx - w] if idx >= w else None for w in windows}

    def fetch_etf_gainers(
        self,
        target_date: Optional[date] = None,
        category: str = "",
        min_amount: float = 1000.0,
    ) -> dict:
        """获取 ETF 的 2日/5日/10日/20日涨幅榜前 10，支持按品类筛选。

        默认自动回退到最近有数据的交易日。
        min_amount 单位为万元，仅对 2 日榜生效（短窗口噪音大，过滤迷你基/妖基）。
        """
        d = target_date or date.today()
        effective_date = self._resolve_effective_date(d)
        if effective_date is None:
            return {
                "target_date": d.isoformat(),
                "effective_date": None,
                "two_day": [],
                "five_day": [],
                "ten_day": [],
                "twenty_day": [],
            }

        lookbacks = self._get_lookback_trade_dates(effective_date, [2, 5, 10, 20])
        two_base = lookbacks.get(2)
        five_base = lookbacks.get(5)
        ten_base = lookbacks.get(10)
        twenty_base = lookbacks.get(20)

        # 拉取所需日期的日线
        daily_map: Dict[date, pd.DataFrame] = {}
        for td in {effective_date, two_base, five_base, ten_base, twenty_base}:
            if td is None:
                continue
            daily_map[td] = self._fetch_etf_daily_for_date(td)

        # 合并基础信息
        df_basic = self._get_etf_list_with_cache()
        if df_basic.empty:
            return {
                "target_date": d.isoformat(),
                "effective_date": effective_date.isoformat(),
                "two_day": [],
                "five_day": [],
                "ten_day": [],
                "twenty_day": [],
            }

        df_basic = df_basic.copy()
        df_basic["category"] = df_basic.apply(
            lambda r: _extract_category(str(r.get("name", "")), str(r.get("benchmark", ""))),
            axis=1,
        )
        if category:
            df_basic = df_basic[df_basic["category"].str.contains(category, na=False)]

        code_name_map = dict(zip(df_basic["code"], df_basic["name"]))
        allowed_codes = set(df_basic["code"].astype(str).tolist())
        from .price_basis import price_change
        factor_map = {}
        for day in daily_map:
            try:
                frame = self._fetch_etf_factors_for_date(day)
                factor_map[day] = {row['code']: row['adj_factor'] for row in frame.to_dict('records')}
            except RuntimeError:
                factor_map[day] = {}

        def _build_ranking(
            end_date: date,
            start_date: Optional[date],
            min_amount_wan: float = 0.0,
        ) -> List[dict]:
            if start_date is None:
                return []
            df_end = daily_map.get(end_date)
            df_start = daily_map.get(start_date)
            if df_end is None or df_start is None or df_end.empty or df_start.empty:
                return []

            # fund_daily 的 amount 单位为千元
            df_end = df_end.copy()
            df_end["amount"] = pd.to_numeric(df_end["amount"], errors="coerce").fillna(0)
            if min_amount_wan > 0:
                df_end = df_end[df_end["amount"] >= min_amount_wan * 10]

            end_quotes = df_end.set_index("code")[["close"]].rename(columns={"close": "close_end"})
            start_quotes = df_start.set_index("code")[["close"]].rename(columns={"close": "close_start"})
            merged = end_quotes.join(start_quotes, how="inner")
            merged = merged[(merged["close_end"] > 0) & (merged["close_start"] > 0)]
            if merged.empty:
                return []
            def adjusted_gain(row):
                value = price_change(row['close_start'], row['close_end'], factor_map.get(start_date,{}).get(str(row.name)), factor_map.get(end_date,{}).get(str(row.name)))
                return float(value) if value is not None else float('nan')
            merged['gain'] = merged.apply(adjusted_gain, axis=1)
            merged = merged.dropna(subset=['gain'])
            merged = merged.sort_values("gain", ascending=False)

            result = []
            for code, row in merged.iterrows():
                code_str = str(code)
                if code_str not in allowed_codes:
                    continue
                result.append({
                    "rank": len(result) + 1,
                    "code": code_str,
                    "name": str(code_name_map.get(code_str, "")),
                    "close": round(float(row["close_end"]), 3),
                    "gain": round(float(row["gain"]), 2),
                })
                if len(result) >= 10:
                    break
            return result

        return {
            "target_date": d.isoformat(),
            "effective_date": effective_date.isoformat(),
            "two_day": _build_ranking(effective_date, two_base, min_amount_wan=min_amount),
            'price_basis': 'adjusted',
            "five_day": _build_ranking(effective_date, five_base),
            "ten_day": _build_ranking(effective_date, ten_base),
            "twenty_day": _build_ranking(effective_date, twenty_base),
        }

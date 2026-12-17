from sqlmodel import Field, SQLModel
from sqlalchemy import UniqueConstraint
from datetime import datetime, date
from typing import Optional


class Stock(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, unique=True)
    name: str
    market: str = "A股"
    exchange: str  # SH / SZ / BJ
    industry: Optional[str] = None
    list_date: Optional[date] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: Optional[datetime] = None


class Bar(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("stock_code", "timestamp", "interval", name="uix_bar_stock_time_interval"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True, foreign_key="stock.code")
    timestamp: datetime
    interval: str = Field(index=True)  # 1d
    open: float
    high: float
    low: float
    close: float
    volume: float
    adjusted: bool = False  # 是否已复权


class Annotation(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True, foreign_key="stock.code")
    timestamp: datetime
    type: str  # note / line / rect
    content: str
    created_at: datetime = Field(default_factory=datetime.utcnow)


class Trade(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: str = Field(index=True)
    stock_code: str = Field(index=True, foreign_key="stock.code")
    direction: str  # buy / sell
    price: float
    quantity: int
    timestamp: datetime


class ReplaySession(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: str = Field(index=True, unique=True)
    stock_code: str = Field(index=True, foreign_key="stock.code")
    start_date: datetime
    end_date: datetime
    initial_capital: float
    created_at: datetime = Field(default_factory=datetime.utcnow)


class WatchlistGroup(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    sort_order: int = Field(default=0)
    created_at: datetime = Field(default_factory=datetime.utcnow)


class WatchlistItem(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("stock_code", name="uix_watchlist_stock"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True, foreign_key="stock.code")
    group_id: Optional[int] = Field(default=None, foreign_key="watchlistgroup.id")
    sort_order: int = Field(default=0)
    created_at: datetime = Field(default_factory=datetime.utcnow)


class RecentView(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("stock_code", name="uix_recent_view_stock"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True, foreign_key="stock.code")
    viewed_at: datetime = Field(default_factory=datetime.utcnow)


class MarketDailyStat(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("stat_date", name="uix_market_daily_stat_date"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    stat_date: date = Field(index=True)
    up: int = 0
    down: int = 0
    flat: int = 0
    limit_up: int = 0
    limit_down: int = 0
    opened_limit: int = 0
    total: int = 0
    total_turnover: float = 0.0
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class IndexDaily(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("code", "trade_date", name="uix_index_daily_code_date"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True)
    name: str
    trade_date: date = Field(index=True)
    open: float
    high: float
    low: float
    close: float
    volume: float
    amount: float
    change: float
    change_pct: float
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class SectorDaily(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("sector_type", "sector_code", "trade_date", name="uix_sector_daily_type_code_date"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    sector_type: str = Field(index=True)  # industry / concept
    sector_code: str = Field(index=True)
    sector_name: str
    trade_date: date = Field(index=True)
    change_pct: float
    volume: float  # Tushare ths_daily 未提供成交额，此处存成交量（手）
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class StockDailyQuote(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("stock_code", "trade_date", name="uix_quote_stock_date"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True, foreign_key="stock.code")
    trade_date: date = Field(index=True)

    close: Optional[float] = None
    change_pct: Optional[float] = None
    amount: Optional[float] = None

    turnover_rate: Optional[float] = None
    turnover_rate_f: Optional[float] = None
    float_mv: Optional[float] = None
    total_mv: Optional[float] = None

    pe: Optional[float] = None
    pe_ttm: Optional[float] = None
    pb: Optional[float] = None
    ps: Optional[float] = None
    ps_ttm: Optional[float] = None
    dv_ratio: Optional[float] = None
    dv_ttm: Optional[float] = None

    updated_at: datetime = Field(default_factory=datetime.utcnow)


class EtfDailyQuote(SQLModel, table=True):
    """后台核对通过的 ETF 源报价；金额保持 Tushare 原始千元口径。"""
    __tablename__ = 'etf_daily_quote'
    __table_args__ = (UniqueConstraint('stock_code', 'trade_date', name='uix_etf_quote_date'),)
    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True)
    trade_date: date = Field(index=True)
    close: float
    pct_chg: float
    amount: float
    data_json: str
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class DataRevision(SQLModel, table=True):
    """已入库源数据的追加式修订记录，与源更新处于同一 SQLite 事务。"""
    __tablename__ = 'data_revision'
    id: Optional[int] = Field(default=None, primary_key=True)
    source: str = Field(index=True)
    subject: str = Field(index=True)
    business_date: date = Field(index=True)
    before_json: str
    after_json: str
    captured_at: datetime = Field(default_factory=datetime.utcnow, index=True)


class RevisionReminderState(SQLModel, table=True):
    __tablename__='revision_reminder_state'
    id: Optional[int] = Field(default=None,primary_key=True)
    group_key: str = Field(index=True)
    upto_revision_id: int = Field(foreign_key='data_revision.id')
    action: str
    effective_date: date = Field(index=True)
    created_at: datetime = Field(default_factory=datetime.utcnow)


class ReviewNote(SQLModel, table=True):
    """每日复盘笔记（一天一篇）"""

    __table_args__ = (UniqueConstraint("note_date", name="uix_review_note_date"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    note_date: date = Field(index=True)
    content: str = ""                      # Markdown 文本
    codes_json: Optional[str] = None       # 关联股票代码列表 JSON，如 ["000001","600519"]
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class ReviewObservation(SQLModel, table=True):
    """有日期与原始依据的关注记录，原始判断不随验证改写。"""
    __tablename__ = "review_observation"
    __table_args__ = (UniqueConstraint("stock_code", "observation_date", name="uix_observation_code_date"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True)
    observation_date: date = Field(index=True)
    reason: str
    criterion: str
    deadline: date
    created_at: datetime = Field(default_factory=datetime.utcnow)


class ReviewStrategySource(SQLModel, table=True):
    __tablename__ = "review_strategy_source"

    observation_id: int = Field(primary_key=True, foreign_key="review_observation.id")
    payload_json: str


class ReviewVerification(SQLModel, table=True):
    __tablename__ = "review_verification"
    __table_args__ = (UniqueConstraint("observation_id", "review_date", name="uix_verification_observation_date"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    observation_id: int = Field(foreign_key="review_observation.id", index=True)
    review_date: date = Field(index=True)
    verdict: str
    explanation: str = ""
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class ReviewVerificationVersion(SQLModel, table=True):
    """升级起留存的人工验证版本；legacy 只代表升级时仍存在的记录。"""
    __tablename__ = "review_verification_version"
    id: Optional[int] = Field(default=None, primary_key=True)
    verification_id: int = Field(foreign_key="review_verification.id", index=True)
    observation_id: int = Field(foreign_key="review_observation.id", index=True)
    review_date: date = Field(index=True)
    verdict: str
    explanation: str = ""
    updated_at: datetime
    captured_at: datetime = Field(default_factory=datetime.utcnow)
    legacy: bool = False


class WeeklyReviewFinal(SQLModel, table=True):
    """显式保存的周报版本及当时导出文件，追加后不可改写。"""
    __tablename__ = "weekly_review_final"
    __table_args__ = (UniqueConstraint("week_start", "version", name="uix_weekly_final_version"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    week_start: date = Field(index=True)
    version: int
    created_at: datetime = Field(default_factory=datetime.utcnow)
    report_json: str
    markdown_text: str
    csv_text: str
    digest: str


class StrategyValueSnapshot(SQLModel, table=True):
    __tablename__ = 'strategy_value_snapshot'

    trade_date: date = Field(primary_key=True)
    generated_at: datetime = Field(default_factory=datetime.utcnow)
    payload_json: str

    @property
    def version(self):
        return 1


class StrategyValueRevision(SQLModel, table=True):
    __tablename__ = 'strategy_value_revision'

    trade_date: date = Field(primary_key=True, foreign_key='strategy_value_snapshot.trade_date')
    version: int = Field(primary_key=True)
    generated_at: datetime
    payload_json: str


class StrategyValueRevisionCheck(SQLModel, table=True):
    __tablename__ = 'strategy_value_revision_check'

    trade_date: date = Field(primary_key=True, foreign_key='strategy_value_snapshot.trade_date')
    revision_id: int


class StrategyValueProfitInputs(SQLModel, table=True):
    __tablename__ = 'strategy_value_profit_inputs'

    report_period: date = Field(primary_key=True)
    payload_json: str


class StrategyShortSnapshot(SQLModel, table=True):
    """First complete post-close ranking published for a confirmed trading day."""
    __tablename__ = 'strategy_short_snapshot'

    trade_date: date = Field(primary_key=True)
    captured_at: datetime = Field(default_factory=datetime.utcnow)
    payload_json: str


class StrategyShortArchiveRun(SQLModel, table=True):
    __tablename__ = 'strategy_short_archive_run'

    trade_date: date = Field(primary_key=True)
    checked_at: datetime
    state: str
    note: str


class StrategyPriceLimit(SQLModel, table=True):
    __tablename__ = 'strategy_price_limit'

    trade_date: date = Field(primary_key=True)
    stock_code: str = Field(primary_key=True)
    upper_price: str
    lower_price: str


class StrategyUniverseDay(SQLModel, table=True):
    __tablename__ = 'strategy_universe_day'

    trade_date: date = Field(primary_key=True)
    payload_json: str


class StrategyPortfolioDay(SQLModel, table=True):
    __tablename__ = 'strategy_portfolio_day'

    trade_date: date = Field(primary_key=True)
    recorded_at: datetime = Field(default_factory=datetime.utcnow)
    payload_json: str


class StrategyPortfolioRevision(SQLModel, table=True):
    __tablename__ = 'strategy_portfolio_revision'

    trade_date: date = Field(primary_key=True)
    revision: int = Field(primary_key=True)
    recorded_at: datetime
    replaced_at: datetime
    reason: str
    payload_json: str


class StrategyValueAdvice(SQLModel, table=True):
    """Cached, dated model advice tied to an exact set of value evidence."""
    __tablename__ = 'strategy_value_advice'

    context_hash: str = Field(primary_key=True)
    trade_date: date = Field(index=True)
    stock_code: str
    model: str
    created_at: datetime = Field(default_factory=datetime.utcnow)
    result_json: str


class ValueRepairPolicy(SQLModel, table=True):
    __tablename__ = 'value_repair_policy'

    effective_on: date = Field(primary_key=True)
    min_relative_return: float
    validated_through: date
    evaluation_json: str


class StrategyRuleVersion(SQLModel, table=True):
    """策略参数及采纳依据。回退同样追加一版。"""
    __tablename__ = "strategy_rule_version"
    __table_args__ = (UniqueConstraint("previous_id", name="uix_strategy_rule_previous"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    previous_id: int
    effective_on: date = Field(index=True)
    parameters_json: str
    evidence_json: str
    action: str
    created_at: datetime = Field(default_factory=datetime.utcnow)


class ReviewCondition(SQLModel, table=True):
    """经用户确认的量化条件；修改追加新版本，不覆盖原始关注文本。"""
    __tablename__ = "review_condition"
    id: Optional[int] = Field(default=None, primary_key=True)
    observation_id: int = Field(foreign_key="review_observation.id", index=True)
    effective_date: date = Field(index=True)
    kind: str  # end_change / hold_change
    operator: str  # ge / le
    threshold_pct: str  # Decimal 百分比文本，避免边界比较的浮点误差
    price_basis: str = "raw"  # 旧版本保留原始收盘口径；新规则由用户明确选择
    note: str
    created_at: datetime = Field(default_factory=datetime.utcnow)


class ReviewReminderState(SQLModel, table=True):
    __tablename__ = "review_reminder_state"
    id: Optional[int] = Field(default=None, primary_key=True)
    reminder_key: str = Field(index=True)
    effective_date: date = Field(index=True)
    snooze_until: Optional[date] = None  # 空值表示已读；非空则在此日重新显示
    created_at: datetime = Field(default_factory=datetime.utcnow)


class ReviewAudit(SQLModel, table=True):
    """独立保存的 AI 审阅及输入快照，不修改人工验证。"""
    __tablename__ = "review_audit"
    id: Optional[int] = Field(default=None, primary_key=True)
    observation_id: int = Field(foreign_key="review_observation.id", index=True)
    review_date: date = Field(index=True)
    context_hash: str = Field(index=True)
    model: str
    prompt_version: int = 1
    context_json: str
    result_json: str
    created_at: datetime = Field(default_factory=datetime.utcnow)


class StockAdjustmentFactor(SQLModel, table=True):
    __tablename__ = "stock_adjustment_factor"
    __table_args__ = (UniqueConstraint("stock_code", "trade_date", name="uix_adjustment_code_date"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True)
    trade_date: date = Field(index=True)
    factor: str
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class ReviewAuditFeedback(SQLModel, table=True):
    """逐条意见的人工标注；修改追加版本，不改写模型原文或人工验证。"""
    __tablename__ = "review_audit_feedback"
    id: Optional[int] = Field(default=None, primary_key=True)
    audit_id: int = Field(foreign_key="review_audit.id", index=True)
    section: str
    item_index: int
    rating: str  # helpful / misunderstood / insufficient
    comment: str = ""
    effective_date: date = Field(index=True)
    created_at: datetime = Field(default_factory=datetime.utcnow)


class ReviewCorrection(SQLModel, table=True):
    __tablename__='review_correction'
    id: Optional[int] = Field(default=None,primary_key=True)
    observation_id:int = Field(index=True,foreign_key='review_observation.id')
    audit_id:int = Field(index=True,foreign_key='review_audit.id')
    feedback_id:int = Field(foreign_key='review_audit_feedback.id')
    section:str
    item_index:int
    effective_date:date = Field(index=True)
    active:bool
    note:str
    created_at:datetime = Field(default_factory=datetime.utcnow)


class ShortTermMinute(SQLModel, table=True):
    __tablename__ = 'short_term_minute'
    __table_args__ = (UniqueConstraint('stock_code', 'bar_time', name='uix_short_minute'),)
    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True)
    bar_time: datetime = Field(index=True)  # UTC；只保存已闭合的真实分钟
    close: str
    amount: str  # 元


class ShortTermPeriod(SQLModel, table=True):
    __tablename__ = 'short_term_period'

    stock_code: str = Field(primary_key=True)
    bar_time: datetime = Field(primary_key=True, index=True)
    opening: str
    close: str
    amount: str


class ShortTermSamplingRound(SQLModel, table=True):
    __tablename__ = 'short_term_sampling_round'

    window_at: datetime = Field(primary_key=True)  # UTC, expected close for 30m, dispatch minute for 1m
    period_minutes: int = Field(primary_key=True)
    checked_at: datetime
    status: str
    expected: int
    received: int


class ShortTermEvent(SQLModel, table=True):
    __tablename__ = 'short_term_event'
    id: Optional[int] = Field(default=None, primary_key=True)
    event_key: str = Field(index=True)
    business_date: date = Field(index=True)
    mode: str = Field(index=True)  # intraday / close
    category: str  # market / sector / stock
    subject: str = Field(index=True)
    kind: str
    title: str
    level: int  # 1=关注 2=明显异动
    cycle: int = 1
    active: bool = True
    notify: bool = True
    notify_after: datetime = Field(default_factory=datetime.utcnow)
    snapshot_json: str
    detected_at: datetime = Field(default_factory=datetime.utcnow)


class ShortTermEventState(SQLModel, table=True):
    __tablename__ = 'short_term_event_state'
    id: Optional[int] = Field(default=None, primary_key=True)
    event_key: str = Field(index=True)
    cycle: int
    level: int
    action: str  # read / ignore / reset
    effective_date: date = Field(index=True)
    created_at: datetime = Field(default_factory=datetime.utcnow)


class SignalFeedback(SQLModel, table=True):
    __tablename__='signal_feedback'
    id: Optional[int] = Field(default=None,primary_key=True)
    event_id: int = Field(foreign_key='short_term_event.id',index=True)
    effective_date: date = Field(index=True)
    rating: str
    comment: str = ''
    created_at: datetime = Field(default_factory=datetime.utcnow)


class Holding(SQLModel, table=True):
    """手动录入的持仓（无台账记录的股票；有台账的以 FIFO 计算为准）"""

    __table_args__ = (UniqueConstraint("stock_code", name="uix_holding_stock"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True, foreign_key="stock.code")
    cost_price: float
    quantity: int
    note: Optional[str] = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class TradeJournal(SQLModel, table=True):
    """真实交易台账（手动录入的买卖记录）"""

    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True)
    direction: str                         # buy / sell
    price: float
    quantity: int
    fee: float = 0.0                       # 佣金+印花税等费用合计（元）
    traded_at: datetime = Field(index=True)
    note: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


class RiskSubscription(SQLModel, table=True):
    __tablename__ = 'risk_subscription'
    fingerprint: str = Field(primary_key=True)
    endpoint: str
    created_at: datetime
    delivered: str = '{}'
    retry_at: Optional[datetime] = None
    failures: int = 0


class DecisionPlan(SQLModel, table=True):
    __tablename__ = 'decision_plan'
    __table_args__ = (UniqueConstraint('code', 'previous'),)
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True)
    previous: int
    created_at: datetime
    content: str
    retired: bool = False


class JournalAccountClose(SQLModel, table=True):
    """User-confirmed closing assets and external cash flow, separate from broker snapshots."""
    __tablename__ = 'journal_account_close'
    trade_date: date = Field(primary_key=True)
    total_assets: float
    net_transfer: float
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class TradeImportDraft(SQLModel, table=True):
    """Only checked fields, never the screenshot. Not part of the ledger."""
    __tablename__ = 'trade_import_draft'
    signature: str = Field(primary_key=True)
    stock_code: str = Field(index=True)
    fill_json: str
    created_at: datetime = Field(default_factory=datetime.utcnow)


class HoldingAuditHistory(SQLModel, table=True):
    __tablename__ = 'holding_audit_history'

    id: Optional[int] = Field(default=None, primary_key=True)
    code: str
    created_at: datetime
    reason: str
    report_json: str


class TradeFeeRecord(SQLModel, table=True):
    """Metadata for new or explicitly reconciled fees. Legacy trades stay untouched."""
    __tablename__ = 'trade_fee_record'

    trade_id: int = Field(primary_key=True, foreign_key='tradejournal.id')
    mode: str
    breakdown: Optional[str] = None


class HoldingReconciliationSnapshot(SQLModel, table=True):
    __tablename__ = 'holding_reconciliation_snapshot'

    id: Optional[int] = Field(default=None, primary_key=True)
    snapshot_date: date = Field(index=True)
    fingerprint: str = Field(unique=True)
    rows_json: str
    created_at: datetime = Field(default_factory=datetime.utcnow)


class HoldingSnapshotTime(SQLModel, table=True):
    """Optional broker clock, preserving the precision supplied by the user."""
    __tablename__ = 'holding_snapshot_time'
    snapshot_id: int = Field(primary_key=True, foreign_key='holding_reconciliation_snapshot.id')
    clock: str


class HoldingSnapshotContext(SQLModel, table=True):
    """Optional account details. Older snapshots describe only the submitted rows."""
    __tablename__ = 'holding_snapshot_context'

    snapshot_id: int = Field(primary_key=True, foreign_key='holding_reconciliation_snapshot.id')
    complete: bool = False
    total_assets: Optional[float] = None
    market_value: Optional[float] = None
    available_cash: Optional[float] = None
    daily_pnl: Optional[float] = None
    net_transfer: Optional[float] = None


class ScreenPreset(SQLModel, table=True):
    """通用选股器保存的条件组合（可作为自定义策略出现在策略选股页）"""

    __table_args__ = (UniqueConstraint("name", name="uix_screen_preset_name"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    conditions_json: str = "[]"           # [{field, op, value}]
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class LimitUpDaily(SQLModel, table=True):
    """涨跌停/炸板明细缓存（Tushare limit_list_d，当天整体覆盖式写入）"""

    __table_args__ = (UniqueConstraint("stock_code", "trade_date", name="uix_limit_daily_code_date"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True)
    trade_date: date = Field(index=True)
    name: str
    limit_type: str = Field(index=True)  # U涨停 / D跌停 / Z炸板
    close: Optional[float] = None
    pct_chg: Optional[float] = None
    amount: Optional[float] = None       # 成交额（元）
    fd_amount: Optional[float] = None    # 封单金额（元）
    turnover_ratio: Optional[float] = None
    float_mv: Optional[float] = None
    total_mv: Optional[float] = None
    first_time: Optional[str] = None     # 首次封板时间 HHMMSS
    last_time: Optional[str] = None      # 最后封板时间 HHMMSS
    open_times: Optional[int] = None     # 开板次数
    up_stat: Optional[str] = None        # 涨停统计，如 "2/3"
    limit_times: Optional[int] = None    # 连板数
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class DragonTigerDaily(SQLModel, table=True):
    """龙虎榜缓存（Tushare top_list，当天整体覆盖式写入）"""

    __table_args__ = (UniqueConstraint("stock_code", "trade_date", name="uix_dragon_tiger_code_date"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True)
    trade_date: date = Field(index=True)
    name: str
    close: Optional[float] = None
    pct_change: Optional[float] = None
    turnover_rate: Optional[float] = None
    amount: Optional[float] = None       # 龙虎榜成交额（元）
    l_buy: Optional[float] = None        # 龙虎榜买入额（元）
    l_sell: Optional[float] = None       # 龙虎榜卖出额（元）
    net_amount: Optional[float] = None   # 龙虎榜净买额（元）
    net_rate: Optional[float] = None     # 净买额占总成交比
    reason: Optional[str] = None         # 上榜原因
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class HotMoneyCatalog(SQLModel, table=True):
    """采集时的名录快照；简称关联不是实名身份或历史归属证明。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    digest: str = Field(index=True, unique=True)
    entries_json: str
    created_at: datetime = Field(default_factory=datetime.utcnow)


class SeatDisclosureBatch(SQLModel, table=True):
    """完整校验后追加的龙虎榜披露版本，保存原始单据和选单口径。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    trade_date: date = Field(index=True)
    digest: str = Field(index=True)
    catalog_id: int = Field(foreign_key="hotmoneycatalog.id")
    raw_json: str
    payload_json: str
    fetched_at: datetime = Field(default_factory=datetime.utcnow)


class SeatFollow(SQLModel, table=True):
    """关注/取消追加留痕；不将当前关注清单冒充历史投资范围。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str = Field(index=True)
    subject: str = Field(index=True)
    active: bool
    created_at: datetime = Field(default_factory=datetime.utcnow)


class BroadFundBatch(SQLModel, table=True):
    """宽基固定篮子的来源快照，修订追加版本，不覆盖旧触发依据。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    start_date: date = Field(index=True)
    end_date: date = Field(index=True)
    digest: str = Field(index=True)
    data_json: str
    raw_json: str
    fetched_at: datetime = Field(default_factory=datetime.utcnow)


class BroadFundEvidence(SQLModel, table=True):
    """人工登记并核对的披露；当前撤回状态与原公告、报告期分别保留。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    evidence_key: str = Field(index=True)
    subject: str
    kind: str
    publication_date: date = Field(index=True)
    report_date: Optional[date] = None
    codes_json: str = '[]'
    source_url: str
    title: str
    summary: str
    active: bool = True
    withdraw_reason: str = ''
    created_at: datetime = Field(default_factory=datetime.utcnow)


class StrategyPickCache(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("strategy_id", "trade_date", name="uix_strategy_pick_cache"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    strategy_id: str = Field(index=True)
    trade_date: date = Field(index=True)
    data_json: str = Field(default="[]")
    created_at: datetime = Field(default_factory=datetime.utcnow)


class BacktestRun(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    strategy_id: str = Field(index=True)
    start_date: date
    end_date: date
    initial_capital: float
    params_json: str = Field(default="{}")
    status: str = Field(default="pending")  # pending / running / completed / failed
    metrics_json: Optional[str] = None
    equity_curve_json: Optional[str] = None
    error_message: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    completed_at: Optional[datetime] = None


class BacktestTrade(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    backtest_run_id: int = Field(index=True, foreign_key="backtestrun.id")
    stock_code: str = Field(index=True)
    direction: str  # buy / sell
    quantity: int
    price: float
    amount: float  # 成交金额 = price * quantity
    commission: float
    trade_date: date
    signal_date: Optional[date] = None
    hold_days: Optional[int] = None
    pnl: Optional[float] = None  # 仅卖出时填写
    raw_json: Optional[str] = None  # 保留 first_limit_date / base_close / has_dragon 等
    created_at: datetime = Field(default_factory=datetime.utcnow)


class FinIncome(SQLModel, table=True):
    """利润表（按报告期），常用字段建列 + data_json 存全科目原文"""

    __table_args__ = (UniqueConstraint("stock_code", "end_date", name="uix_fin_income_code_date"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True, foreign_key="stock.code")
    end_date: date = Field(index=True)  # 报告期
    f_ann_date: Optional[date] = None  # 实际公告日（用于判断更新）
    total_revenue: Optional[float] = None  # 营业总收入
    revenue: Optional[float] = None  # 营业收入
    operate_cost: Optional[float] = None  # 营业成本
    n_income_attr_p: Optional[float] = None  # 归母净利润
    basic_eps: Optional[float] = None  # 基本每股收益
    data_json: Optional[str] = None  # 全科目原文 JSON
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class FinBalance(SQLModel, table=True):
    """资产负债表（按报告期）"""

    __table_args__ = (UniqueConstraint("stock_code", "end_date", name="uix_fin_balance_code_date"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True, foreign_key="stock.code")
    end_date: date = Field(index=True)
    f_ann_date: Optional[date] = None
    total_assets: Optional[float] = None  # 资产总计
    total_liab: Optional[float] = None  # 负债合计
    total_hldr_eqy_inc_min_int: Optional[float] = None  # 股东权益合计（含少数股东）
    total_hldr_eqy_exc_min_int: Optional[float] = None  # 归母股东权益
    total_cur_assets: Optional[float] = None  # 流动资产合计
    total_cur_liab: Optional[float] = None  # 流动负债合计
    money_cap: Optional[float] = None  # 货币资金
    inventories: Optional[float] = None  # 存货
    accounts_receiv: Optional[float] = None  # 应收账款
    goodwill: Optional[float] = None  # 商誉
    data_json: Optional[str] = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class FinCashflow(SQLModel, table=True):
    """现金流量表（按报告期）"""

    __table_args__ = (UniqueConstraint("stock_code", "end_date", name="uix_fin_cashflow_code_date"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    stock_code: str = Field(index=True, foreign_key="stock.code")
    end_date: date = Field(index=True)
    f_ann_date: Optional[date] = None
    n_cashflow_act: Optional[float] = None  # 经营活动现金流净额
    n_cashflow_inv_act: Optional[float] = None  # 投资活动现金流净额
    n_cash_flows_fnc_act: Optional[float] = None  # 筹资活动现金流净额
    free_cashflow: Optional[float] = None  # 自由现金流
    data_json: Optional[str] = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class FinHighlight(SQLModel, table=True):
    """每日亮点 Top100 榜单（stat_date 当天重算整体覆盖）"""

    __table_args__ = (UniqueConstraint("stat_date", "code", name="uix_fin_highlight_date_code"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    stat_date: date = Field(index=True)
    code: str = Field(index=True, foreign_key="stock.code")
    rank: int
    good_count: int = 0
    risk_count: int = 0
    tags_json: Optional[str] = None  # [{type, label}]
    metrics_json: Optional[str] = None  # 最新期核心指标快照
    updated_at: datetime = Field(default_factory=datetime.utcnow)

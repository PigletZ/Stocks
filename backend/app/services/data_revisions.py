"""SQLite 事务内保留源更新；读取修订及相关原始记录不回源、不调用 AI。"""
import json
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, text
from sqlmodel import select

from ..models import (Bar, DataRevision, EtfDailyQuote, FinIncome, FinBalance, FinCashflow, StrategyPriceLimit,
    StockDailyQuote, StockAdjustmentFactor, MarketDailyStat, IndexDaily,
    ReviewObservation, ShortTermEvent)
from .financial_fields import FIELD_MAPS

SH = timezone(timedelta(hours=8))
SOURCES = {'stock_quotes':'股票日线', 'stock_factors':'股票复权因子', 'etf_quotes':'ETF 日线',
    'financial_income':'利润表', 'financial_balance':'资产负债表', 'financial_cashflow':'现金流量表',
    'financial_adjusted_profit':'扣非净利润',
    'market':'市场统计', 'index':'主要指数', 'stock_daily_bars':'股票未复权日线',
    'strategy_limits':'股票涨跌停价'}
LABELS = {'close':'收盘价（元）','change_pct':'涨跌幅（%）','pct_chg':'涨跌幅（%）',
    'source_amount':'成交额（千元，源单位）','amount':'成交额（元）','factor':'复权因子',
    'total_revenue':'营业总收入（元）','revenue':'营业收入（元）','n_income_attr_p':'归母净利润（元）',
    'n_cashflow_act':'经营现金流净额（元）','f_ann_date':'实际公告日','report_type':'报表类型',
    'total_assets':'总资产（元）','total_liab':'总负债（元）','oper_cost':'营业成本（元）',
    'cached_f_ann_date':'已入库实际公告日','profit_dedt':'扣非净利润（元）','announced_on':'公告日',
    'up':'上涨家数','down':'下跌家数','flat':'平盘家数','total_turnover':'市场成交额（元）',
    'upper_price':'涨停价（元）','lower_price':'跌停价（元）'}


def install_triggers(engine):
    """仅增加表和 UPDATE 触发器，不扫描、改写或臆造存量历史。"""
    if engine.dialect.name != 'sqlite':
        raise RuntimeError('数据修订记录仅支持当前 SQLite 部署')
    DataRevision.__table__.create(engine, checkfirst=True)
    EtfDailyQuote.__table__.create(engine, checkfirst=True)
    specs = [(StockDailyQuote,'stock_quotes','stock_code','trade_date',None),
        (StockAdjustmentFactor,'stock_factors','stock_code','trade_date',['factor']),
        (Bar,'stock_daily_bars','stock_code','timestamp',['open','high','low','close','volume']),
        (StrategyPriceLimit,'strategy_limits','stock_code','trade_date',['upper_price','lower_price']),
        (EtfDailyQuote,'etf_quotes','stock_code','trade_date',['close','pct_chg','amount']),
        (MarketDailyStat,'market',None,'stat_date',None), (IndexDaily,'index','code','trade_date',None),
        (FinIncome,'financial_income','stock_code','end_date',['f_ann_date']),
        (FinBalance,'financial_balance','stock_code','end_date',['f_ann_date']),
        (FinCashflow,'financial_cashflow','stock_code','end_date',['f_ann_date'])]
    with engine.begin() as connection:
        tables = set(connection.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).scalars())
        for model, source, subject, period, fields in specs:
            table = model.__tablename__
            if table not in tables:
                continue
            fields = fields or [c.name for c in model.__table__.columns if c.name not in
                ('id','stock_code','code',period,'updated_at','name')]
            raw = source.startswith('financial_') or source == 'etf_quotes'
            def snapshot(prefix):
                pairs = ','.join("'%s',%s.\"%s\"" % (field,prefix,field) for field in fields)
                result = 'json_object('+pairs+')'
                if raw:
                    # JSON 原始字段也保留；不因键序、100/100.0 或 updated_at 变化产生修订。
                    base = "CASE WHEN json_valid(%s.data_json) THEN %s.data_json ELSE '{}' END" % (prefix,prefix)
                    paths = ','.join("'$.%s',%s.\"%s\"" % ('cached_f_ann_date' if field=='f_ann_date' else field,prefix,field) for field in fields)
                    result = 'json_set('+base+','+paths+')'
                return result
            changed = ' OR '.join('OLD."%s" IS NOT NEW."%s"' % (field,field) for field in fields)
            if raw:
                old = "CASE WHEN json_valid(OLD.data_json) THEN OLD.data_json ELSE '{}' END"
                new = "CASE WHEN json_valid(NEW.data_json) THEN NEW.data_json ELSE '{}' END"
                changed += " OR (OLD.data_json IS NOT NEW.data_json AND (EXISTS(SELECT 1 FROM json_each(%s) a LEFT JOIN json_each(%s) b ON a.key=b.key WHERE b.key IS NULL OR a.value IS NOT b.value)" % (old,new)
                changed += " OR EXISTS(SELECT 1 FROM json_each(%s) b LEFT JOIN json_each(%s) a ON a.key=b.key WHERE a.key IS NULL)))" % (new,old)
            identifier = 'NEW."'+subject+'"' if subject else "'market'"
            business_date = 'NEW."'+period+'"'
            if model is Bar:
                changed = 'NEW.interval = \'1d\' AND NEW.adjusted = 0 AND (' + changed + ')'
                business_date = 'date(NEW.timestamp)'
            sql = '''CREATE TRIGGER IF NOT EXISTS audit_revision_%s AFTER UPDATE ON "%s"
                WHEN (%s) BEGIN
                INSERT INTO data_revision(source,subject,business_date,before_json,after_json,captured_at)
                VALUES('%s',%s,%s,%s,%s,strftime('%%Y-%%m-%%d %%H:%%M:%%f','now'));
                END''' % (source,table,changed,source,identifier,business_date,snapshot('OLD'),snapshot('NEW'))
            connection.execute(text(sql))


def changes(row):
    before, after = json.loads(row.before_json), json.loads(row.after_json)
    keys = sorted(set(before) | set(after))
    def label(key):
        if key=='amount' and row.source in ('etf_quotes','index'):return '成交额（千元，源单位）'
        if row.source=='index' and key in ('open','high','low','close','change'):return {'open':'开盘点位','high':'最高点位','low':'最低点位','close':'收盘点位','change':'涨跌点数'}[key]
        return LABELS.get(key) or FIELD_MAPS.get(row.source.removeprefix('financial_'),{}).get(key,key)
    return [{'field':key,'label':label(key),'before':before.get(key),'after':after.get(key),
        'kind':'added' if key not in before else 'removed' if key not in after else 'changed'}
        for key in keys if key not in before or key not in after or before[key] != after[key]]


def view(row, detailed=False):
    delta = changes(row)
    return {'id':row.id,'source':row.source,'source_label':SOURCES.get(row.source,row.source),
        'subject':row.subject,'business_date':str(row.business_date),
        'captured_at':row.captured_at.replace(tzinfo=timezone.utc).isoformat(),
        'changed_fields':len(delta),'changes':delta if detailed else delta[:3]}


def predicates(as_of, days=30, source=None, subject=None, business_date=None):
    cutoff = datetime.combine(as_of+timedelta(days=1),time.min)-timedelta(hours=8)
    result = [DataRevision.captured_at < cutoff, DataRevision.captured_at >= cutoff-timedelta(days=days),
              DataRevision.business_date <= as_of]
    if source:result.append(DataRevision.source==source)
    if subject:result.append(DataRevision.subject==subject)
    if business_date:result.append(DataRevision.business_date==business_date)
    return result


def listing(session, as_of, days=30, source=None, subject=None, business_date=None, page=1):
    filters = predicates(as_of,days,source,subject,business_date)
    total = session.exec(select(func.count()).select_from(DataRevision).where(*filters)).one()
    rows = session.exec(select(DataRevision).where(*filters).order_by(DataRevision.captured_at.desc(),DataRevision.id.desc()).offset((page-1)*20).limit(20)).all()
    return {'as_of':str(as_of),'days':days,'total':total,'page':page,'page_size':20,
        'sources':[{'key':key,'label':value} for key,value in SOURCES.items()],
        'items':[view(row) for row in rows]}


def detail(session, row, as_of):
    result = view(row,True)
    cutoff = datetime.combine(as_of+timedelta(days=1),time.min)-timedelta(hours=8)
    observations, events = [], []
    if row.source in ('stock_quotes','stock_factors'):
        observations = session.exec(select(ReviewObservation).where(ReviewObservation.stock_code==row.subject,
            ReviewObservation.observation_date<=row.business_date,ReviewObservation.deadline>=row.business_date,
            ReviewObservation.created_at<cutoff).order_by(ReviewObservation.id.desc()).limit(21)).all()
    if row.source in ('stock_quotes','stock_factors','market','index'):
        ids = select(func.max(ShortTermEvent.id)).where(ShortTermEvent.business_date==row.business_date,
            ShortTermEvent.detected_at<cutoff,
            ShortTermEvent.subject==(row.subject if row.source.startswith('stock') else 'market')).group_by(ShortTermEvent.event_key)
        events = session.exec(select(ShortTermEvent).where(ShortTermEvent.id.in_(ids)).order_by(ShortTermEvent.id.desc()).limit(21)).all()
    result['related'] = {'observations':[{'id':r.id,'date':str(r.observation_date),'reason':r.reason} for r in observations[:20]],
        'events':[{'id':r.id,'date':str(r.business_date),'title':r.title,'mode':r.mode} for r in events[:20]],
        'truncated':len(observations)>20 or len(events)>20,
        'note':'列出该股有效期内的关注及该数据日触发，属于可能相关的记录，不表示结论已被推翻；其他区间引用仍需核对。原始触发和人工验证均未修改。'}
    result['impact'] = ('价值快照的盈利基准和正常化估值可能变化，可核对当日版本。' if row.source == 'financial_adjusted_profit' else
        '财报指标、累计与单季拆分、同比及标签可能变化，需核对当前报表版本。' if row.source.startswith('financial') else
        'ETF 区间表现及方向汇总可能变化；宽基资金批次为独立快照，需另行核对。' if row.source=='etf_quotes' else
        '区间价格比较、自动条件核对或市场背景可能变化，建议重新核对相关依据。')
    return result

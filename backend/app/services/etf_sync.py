"""后台补齐近期 ETF 报价及区间端点，保留独立核验版本和真实失败原因。"""
import json
from datetime import datetime, timedelta
from sqlalchemy.dialects.sqlite import insert
from ..models import EtfDailyQuote
from .etf_service import EtfService
from .etf_cache import EtfFrameCache
from .job_monitor import record_progress, tracked_job
from .collection_timing import record_missing


def write_quotes(session, day, frame):
    values = []
    for row in json.loads(frame.to_json(orient='records')):
        code = row.pop('code')
        values.append({'stock_code':code,'trade_date':day,'close':row['close'],
            'pct_chg':row['pct_chg'],'amount':row['amount'],'data_json':json.dumps(row,sort_keys=True,ensure_ascii=False),
            'updated_at':datetime.utcnow()})
    for offset in range(0,len(values),100):
        statement = insert(EtfDailyQuote).values(values[offset:offset+100])
        session.exec(statement.on_conflict_do_update(index_elements=['stock_code','trade_date'],
            set_={key:getattr(statement.excluded,key) for key in ('close','pct_chg','amount','data_json','updated_at')}))
    session.commit()
    return len(values)


def sync_quotes(session, target, service=None, force=False):
    service = service or EtfService()
    dates = service._fetch_trade_dates(target-timedelta(days=100),target)
    if not dates:raise RuntimeError('没有已确认交易日，不尝试猜测 ETF 报价日期')
    service._fetch_etf_basic_list()
    ends = dates[-3:]; needed = set(ends)
    for day in ends:
        index = dates.index(day)
        needed.update(dates[index-n] for n in (2,5,10,20) if index>=n)
    for day in sorted(needed):
        service.begin_request()
        try:
            saved = service._frame_cache.get('daily-'+day.strftime('%Y%m%d'))
            # 近期三日重新核验；更早区间端点复用已校验缓存，避免重复全市场回源。
            if saved is not None and day not in ends and not force:
                try:frame = service._normalize_daily(saved[1],day)
                except (ValueError,KeyError,TypeError):frame = service._fetch_etf_daily_for_date(day,force=True)
            else:frame = service._fetch_etf_daily_for_date(day,force=force or day in ends)
            if frame.empty:
                record_missing(day,f'{day} ETF 日线尚未发布或未返回，等待补齐');continue
            if service.cache_fallbacks():
                record_progress(failed=1,message=f'{day} ETF 最新核验失败，保留已有报价及其采集时间',unit='数据集')
                continue
            # 独立实例只读文件，确认采集不是只停留在进程内存。
            durable = EtfFrameCache(service._frame_cache.directory).get('daily-'+day.strftime('%Y%m%d'))
            if durable is None:raise RuntimeError('ETF 报价未成功持久保存')
            normalized = service._normalize_daily(durable[1],day)
            if normalized.set_index('code')[['close','pct_chg','amount']].sort_index().to_json() != frame.set_index('code')[['close','pct_chg','amount']].sort_index().to_json():
                raise RuntimeError('ETF 缓存文件与本次采集内容不一致')
            count = write_quotes(session,day,normalized)
            record_progress(succeeded=1,written_rows=count,message=f'{day} ETF 报价已核对并保存 {count} 条',unit='数据集')
        except Exception as error:
            session.rollback()
            record_progress(failed=1,message=f'{day} ETF 报价：{error}',unit='数据集')


@tracked_job('etf-quotes')
def sync_recent_quotes(session,target,force=False):
    return sync_quotes(session,target,force=force)

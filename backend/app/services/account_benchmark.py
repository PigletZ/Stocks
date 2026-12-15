"""Keep the account comparison index outside the public overview list."""
import math
from datetime import datetime, timedelta

from sqlalchemy.dialects.sqlite import insert
from sqlmodel import select

from ..models import IndexDaily
from .job_monitor import record_progress
from .overview_service import OverviewService


def sync_benchmark(session, target, client=None):
    start = target - timedelta(days=730)
    def available(code):
        return set(session.exec(select(IndexDaily.trade_date).where(
            IndexDaily.code == code, IndexDaily.trade_date.between(start, target))))
    missing = available('000001') - available('000300')
    if not missing:
        return 0
    try:
        pro = client or OverviewService()._get_tushare_pro()
        frame = pro.index_daily(ts_code='000300.SH', start_date=min(missing).strftime('%Y%m%d'),
                                end_date=max(missing).strftime('%Y%m%d'))
        rows = {}
        for item in frame.to_dict('records'):
            day = datetime.strptime(str(item['trade_date']), '%Y%m%d').date()
            if day not in missing:
                continue
            if item['ts_code'] != '000300.SH' or day in rows:
                raise ValueError('指数数据不匹配')
            values = {k: float(item[k]) for k in ('open', 'high', 'low', 'close', 'amount', 'change')}
            values.update(volume=float(item['vol']), change_pct=float(item['pct_chg']))
            if not all(map(math.isfinite, values.values())) or not (
                    0 < values['low'] <= min(values['open'], values['close'])
                    <= max(values['open'], values['close']) <= values['high']):
                raise ValueError('指数行情异常')
            rows[day] = dict(code='000300', name='沪深300', trade_date=day, **values)
        if rows:
            session.execute(insert(IndexDaily).on_conflict_do_nothing(index_elements=['code', 'trade_date']),
                            list(rows.values()))
            session.commit()
            record_progress(succeeded=1, written_rows=len(rows))
        if missing - rows.keys():
            record_progress(deferred=1, message='账户收益 · 沪深300尚有缺口')
        return len(rows)
    except Exception as exc:
        session.rollback()
        record_progress(deferred=1, message=f'账户收益 · 沪深300待补（{type(exc).__name__}）')
        return 0

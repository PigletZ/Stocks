"""只在指定行业和调用上限内补齐同行对照所需的历史利润表。"""
import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session
from app.database import engine
from app.services.financial_coverage import coverage_plan, latest_cached_period, relevant_industries
from app.services.financial_service import FinancialService
from app.services.job_monitor import record_progress, tracked_job
from app.services.review_workbench import today_shanghai
from app.services.runtime_state import RuntimeStore, utc_now
from app.services.tushare_client import TushareError


@tracked_job('financial-coverage', lock_key='financial')
def fill(session, industries, period, candidates, max_stocks):
    service = FinancialService()
    store = RuntimeStore()
    state = store.read('financial-coverage-attempts') or {}
    now = utc_now()
    key = str(period)
    previous = {} if state.get('period') != key else state.get('attempts', {})
    attempts = {code: value for code, value in previous.items()
                if now.timestamp() - value < 7 * 86400}
    attempted = 0
    # 上游未返回完整期时留待下次，避免反复占用额度。
    for code, _, _ in candidates:
        if code in attempts:
            continue
        attempted += 1
        try:
            counts = service.refresh_stock(code, session, strict=True)
            record_progress(succeeded=1, written_rows=sum(counts.values()), unit='股票')
        except TushareError:
            session.rollback()
            raise
        except RuntimeError:
            session.rollback()
            record_progress(failed=1, message='部分财报未齐备，保留已有缓存', unit='股票')
        attempts[code] = now.timestamp()
        store.write('financial-coverage-attempts', {'period': key, 'attempts': attempts})
        time.sleep(.25)
        if attempted >= max_stocks:
            break
    after, remaining = coverage_plan(session, industries, period)
    print(json.dumps({'period': key, 'attempted': attempted, 'after': after,
                      'remaining_candidates': len(remaining)}, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--industry', action='append', help='可重复填写；默认为常看的最多五个行业')
    parser.add_argument('--period', type=date.fromisoformat)
    parser.add_argument('--max-stocks', type=int, choices=range(1, 51), default=10, metavar='1..50')
    parser.add_argument('--apply', action='store_true', help='显式开启取数；否则只输出本地覆盖情况')
    args = parser.parse_args()
    today = today_shanghai()
    with Session(engine) as session:
        period = args.period or latest_cached_period(session, today)
        if not period or period > today or (period.month, period.day) not in ((3, 31), (6, 30), (9, 30), (12, 31)):
            parser.error('指定一个已结束的标准报告期')
        industries = list(dict.fromkeys(args.industry or relevant_industries(session)))
        if not industries or len(industries) > 5 or any('银行' in name for name in industries):
            parser.error('请选择一至五个支持财务对比的行业')
        coverage, gaps = coverage_plan(session, industries, period)
        print(json.dumps({'period': str(period), 'coverage': coverage, 'candidates': len(gaps),
                          'max_stocks': args.max_stocks}, ensure_ascii=False), flush=True)
        if args.apply and gaps:
            fill(session, industries, period, gaps, args.max_stocks)


if __name__ == '__main__':
    main()

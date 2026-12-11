"""Observe changes to the published adjusted earnings already read by value snapshots."""
import json
import re
from collections import defaultdict
from datetime import date
from math import isfinite

from sqlmodel import select

from ..models import DataRevision, StrategyValueProfitInputs
from .runtime_state import utc_now


PROFIT_SOURCE = 'financial_adjusted_profit'


def normalize_profit_period(source, period):
    compact = period.strftime('%Y%m%d')
    frame = source.fina_indicator_vip(period=compact, fields='ts_code,ann_date,end_date,profit_dedt,update_flag')
    by_symbol = defaultdict(dict)
    for row in frame.to_dict(orient='records'):
        symbol = str(row.get('ts_code'))
        published = str(row.get('ann_date'))
        if (not re.fullmatch(r'[0-9]{6}\.(SH|SZ)', symbol) or not re.fullmatch(r'[0-9]{8}', published)
                or str(row.get('end_date')) != compact):
            continue
        try:
            announced = date(int(published[:4]), int(published[4:6]), int(published[6:])).isoformat()
            profit = float(row.get('profit_dedt'))
        except (OverflowError, TypeError, ValueError):
            continue
        if not isfinite(profit):
            continue
        updated = str(row.get('update_flag')) == '1'
        versions = by_symbol[symbol]
        previous = versions.get(announced)
        if previous is None or updated > previous[0]:
            versions[announced] = updated, profit
        elif updated == previous[0] and profit != previous[1]:
            versions[announced] = updated, None
    return {symbol: {day: profit for day, (_, profit) in versions.items()} for symbol, versions in by_symbol.items()}


def profit_on(versions, day):
    announced = max((key for key in versions if key <= day), default=None)
    return {'announced_on': announced, 'profit_dedt': versions[announced]} if announced else {}


def save_profit_inputs(session, period, received):
    record = session.get(StrategyValueProfitInputs, period)
    if record is None:
        session.add(StrategyValueProfitInputs(report_period=period, payload_json=json.dumps(received, allow_nan=False)))
        return
    stored = json.loads(record.payload_json)
    changed = False
    observed_at = utc_now().replace(tzinfo=None)
    for symbol, versions in received.items():
        previous = stored.setdefault(symbol, {})
        for announced, profit in sorted(versions.items()):
            if announced in previous and previous[announced] == profit:
                continue
            before = profit_on(previous, announced)
            after = {'announced_on': announced, 'profit_dedt': profit}
            if before.get('profit_dedt') is not None or profit is not None:
                session.add(DataRevision(source=PROFIT_SOURCE, subject=symbol.split('.')[0], business_date=period,
                                         before_json=json.dumps(before), after_json=json.dumps(after), captured_at=observed_at))
            previous[announced] = profit
            changed = True
    if changed:
        record.payload_json = json.dumps(stored, allow_nan=False)


def excluded_profits(session, periods, as_at, cutoff):
    revision = DataRevision
    records = session.exec(select(revision.subject, revision.business_date, revision.after_json).where(
        revision.source == PROFIT_SOURCE, revision.business_date.in_(periods), revision.captured_at >= cutoff))
    as_of = as_at.isoformat()
    return {(code, period) for code, period, after in records if published_profit_by(json.loads(after), as_of)}


def published_profit_by(evidence, day):
    return bool((published := evidence.get('announced_on')) and published <= day)

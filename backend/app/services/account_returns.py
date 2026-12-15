"""Time-weighted account returns. Unknown flows and missing closes break the chain."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from fastapi import HTTPException
from sqlalchemy import delete, update
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import select

from ..models import IndexDaily, JournalAccountClose as Close, StockDailyQuote, TradeJournal
from . import trade_fees as fees
from .etf_service import EtfService
from .holding_reconciliation import snapshot_summaries
from .holding_scope import SH, utc
from .journal_service import JournalService
from .price_basis import positive_decimal, price_change
from .runtime_state import utc_now
from .trade_fees import dec, money


def closed_through(now):
    local = utc(now).astimezone(SH)
    return local.date() if local.time() >= time(15) else local.date() - timedelta(days=1)


def trading_days(start, end, calendar=None):
    calendar = calendar or EtfService().cached_trade_dates
    dates, missing = set(), []
    for year in range(start.year, end.year + 1):
        first, last = max(start, date(year, 1, 1)), min(end, date(year, 12, 31))
        if first > last:
            continue
        cached = calendar(first, last)
        if cached is None:
            missing.append(year)
        else:
            dates.update(d for d in cached[0] if first <= d <= last)
    return sorted(dates), missing


def edit_close(session, day, revision, amounts=None, now=None, calendar=None):
    if amounts is None:
        stmt = delete(Close).where(Close.trade_date == day, Close.updated_at == revision)
    else:
        stamp = utc(now or utc_now())
        if day > closed_through(stamp) or day < date(1990, 1, 1):
            raise HTTPException(422, '请选择已经收盘的交易日')
        days, missing = trading_days(day, day, calendar)
        if not days:
            raise HTTPException(422, '请先同步该年交易日历' if missing else '该日不是交易日')
        if any(dec(x) != dec(money(x)) for x in amounts.values()):
            raise HTTPException(422, '金额最多保留两位小数')
        values = dict(**amounts, updated_at=stamp.replace(tzinfo=None))
        if revision is None:
            stmt = insert(Close).values(trade_date=day, **values).on_conflict_do_nothing()
        else:
            stmt = update(Close).where(Close.trade_date == day, Close.updated_at == revision).values(**values)
    if session.execute(stmt).rowcount != 1:
        session.rollback()
        raise HTTPException(409, '收盘记录已变化，请刷新后重新核对')
    session.commit()
    return {'ok': True}


def sources(session, end):
    rows = {}
    for snap in snapshot_summaries(session):
        day = date.fromisoformat(snap['date'])
        if day > end or not snap['complete'] or rows.get(day, {}).get('source') == 'snapshot':
            continue
        clock = snap['captured_time']
        account = snap['account']
        total = account.get('total_assets')
        ready = bool(clock and clock >= '15:00' and positive_decimal(total))
        if not ready and day in rows:
            continue
        rows[day] = dict(source='snapshot' if ready else 'unverified', assets=total if ready else None,
                         clock=clock, flow=account.get('net_transfer') if ready else None)
    for row in session.exec(select(Close).where(Close.trade_date <= end)):
        rows[row.trade_date] = dict(source='manual', assets=row.total_assets, flow=row.net_transfer,
                                    revision=row.updated_at.isoformat())
    return rows


def summarize(segment, indices):
    first, last = segment[0], segment[-1]
    nav = peak = dec(1)
    worst = dec(0)
    peak_idx = high = low = 0
    recovery = None
    for i, row in enumerate(segment):
        if i:
            nav *= 1 + row.pop('_rate')
        row['nav'] = round(float(nav), 8)
        row['cumulative'] = round(float((nav - 1) * 100), 4)
        for key, code in [('sh', '000001'), ('csi', '000300')]:
            change = price_change(indices.get((code, first['day'])), indices.get((code, row['day'])), basis='raw')
            row[key] = round(float(change), 4) if change is not None else None
        # Reciprocal daily factors (e.g. 0.9 then 10/9) may leave a sub-cent decimal tail.
        if peak - nav <= peak * dec('1e-18'):
            if worst and recovery is None:
                recovery = i
            peak, peak_idx = nav, i
        decline = 1 - nav / peak
        if decline > worst:
            worst, high, low, recovery = decline, peak_idx, i, None
    return dict(start=first['day'], end=last['day'], count=len(segment)-1,
                pnl=money(sum(dec(r['pnl']) for r in segment[1:])), change=last['cumulative'],
                drawdown=money(worst * 100), peak=segment[high]['day'], trough=segment[low]['day'],
                recovered=segment[recovery]['day'] if recovery is not None else None,
                recovery_days=recovery-low if recovery is not None else None)


def contributions(session, now, day):
    """Lifetime ledger only, marking every open position at the same session."""
    trades = session.exec(select(TradeJournal).where(TradeJournal.traded_at <= utc(now).replace(tzinfo=None))
                          .order_by(TradeJournal.traded_at, TradeJournal.id)).all()
    if not trades:
        return []
    metadata = fees.records(session)
    lots, sales, invalid = fees.match_fifo(trades, metadata)
    names = JournalService._stock_names(session, set(lots))
    marks = dict(session.exec(select(StockDailyQuote.stock_code, StockDailyQuote.close).where(
        StockDailyQuote.trade_date == day, StockDailyQuote.stock_code.in_(list(lots)))).all()) if day else {}
    realized, flags, latest = defaultdict(lambda: dec(0)), defaultdict(set), {}
    for t in trades:
        code = t.stock_code
        latest[code] = utc(t.traded_at).astimezone(SH).date()
        flags[code].add(fees.state(t, metadata.get(t.id)))
        if t.id in sales:
            realized[code] += sum(part[3] for part in sales[t.id][0])
    rows = []
    for code, queue in lots.items():
        pos = fees.inventory(queue)
        status = flags[code]
        reason = None
        if code in invalid:
            reason = '成交异常'
        elif 'pending' in status:
            reason = '费用待补'
        elif queue and (not day or latest[code] > day or not positive_decimal(marks.get(code))):
            reason = '待收盘行情'
        open_pnl = dec(marks[code]) * pos['quantity'] - pos['basis'] if queue and not reason else dec(0)
        rows.append(dict(code=code, name=names.get(code), quantity=pos['quantity'], reason=reason,
                         estimated='estimated' in status, legacy='legacy' in status,
                         pnl=None if reason else money(realized[code] + open_pnl)))
    return sorted(rows, key=lambda r: (r['pnl'] is None, -(r['pnl'] or 0), r['code']))


def report(session, now=None, calendar=None):
    now = utc(now or utc_now())
    end = closed_through(now)
    data = sources(session, end)
    start = min([end - timedelta(days=40), *data]).replace(day=1)
    days, missing = trading_days(start, end, calendar)
    indices = {(code, day): price for code, day, price in session.exec(select(
        IndexDaily.code, IndexDaily.trade_date, IndexDaily.close).where(
            IndexDaily.code.in_(['000001', '000300']), IndexDaily.trade_date.between(start, end)))}
    segments, rows = [], []
    previous = None
    for d in days:
        row = dict(day=d, source='missing', assets=None, flow=None, pnl=None, change=None)
        row.update(data.get(d, {}))
        rows.append(row)
        if row['assets'] is None:
            previous = None
            continue
        if previous and any(previous['day'].year <= y <= d.year for y in missing):
            previous = None
        if previous and row['flow'] is not None and dec(row['assets']) > dec(row['flow']):
            base = dec(previous['assets'])
            gain = dec(row['assets']) - dec(row['flow']) - base
            row.update(pnl=money(gain), change=round(float(gain * 100 / base), 4), _rate=gain / base)
        else:
            row['break_reason'] = ('flow' if row['flow'] is None else
                                   'unusable' if previous else 'baseline')
            segments.append([])
        segments[-1].append(row)
        previous = row
    mark_day = days[-1] if days and not any(y >= days[-1].year for y in missing) else None
    return dict(days=rows, missing_years=missing, segments=[summarize(s, indices) for s in segments],
                through=end, mark_day=mark_day, contributions=contributions(session, now, mark_day),
                unverified_dates=sorted(set(data) - set(days)))

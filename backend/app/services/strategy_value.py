"""Generate value observations from company fundamentals and closing valuation data."""
import json
from collections import Counter, defaultdict
from datetime import date, timedelta
from math import isfinite
from statistics import median

from sqlalchemy import case, func
from sqlmodel import select

from ..config import settings
from ..models import (DataRevision, FinBalance, FinCashflow, FinIncome, StockDailyQuote,
                      StrategyValueRevisionCheck, StrategyValueSnapshot)
from .etf_service import EtfService
from .holding_scope import SH, cutoff_for, utc
from .job_monitor import record_progress, tracked_job
from .review_records import chunks
from .runtime_state import RuntimeStore, utc_now
from .strategy_discovery import PAGE_SIZE, _industry, _selection, _universe
from .strategy_value_repair import LOOKBACK, build_repair
from .strategy_value_profits import (PROFIT_SOURCE, excluded_profits, normalize_profit_period, profit_on,
                                     published_profit_by, save_profit_inputs)
from .strategy_value_reminders import save_value_reminders
from .strategy_value_validation import active_threshold, policy_status, study_plan
from .strategy_value_versions import append_snapshot, latest_source_revision, mark_revision_check, snapshot_record, version_options
from .tushare_client import TushareClient


RULES = {'version': 1, 'min_peer_count': 5, 'min_discount': .2, 'min_cash_coverage': .8,
         'max_debt_ratio': .7, 'min_adjusted_profit_ratio': .7, 'max_investment_ratio': .3}
MIN_COVERAGE = .8
FINANCIAL_INDUSTRIES = ('银行', '证券', '保险', '金融')
RECOVERY_SESSIONS = 4
STATEMENT_SOURCE = {FinBalance: 'financial_balance', FinCashflow: 'financial_cashflow', FinIncome: 'financial_income'}
QUOTE_FIELDS = ('close', 'amount', 'total_mv', 'pe_ttm')
STATEMENT_COLUMNS = {
    FinIncome: (FinIncome.n_income_attr_p, 'total_profit', 'invest_income', 'fv_value_chg_gain', 'asset_disp_income'),
    FinCashflow: (FinCashflow.n_cashflow_act, 'c_pay_acq_const_fiolta'),
    FinBalance: (FinBalance.total_assets, FinBalance.total_liab, FinBalance.total_hldr_eqy_exc_min_int),
}
STATEMENT_FIELDS = {
    source: {'report_type', 'cached_f_ann_date', 'f_ann_date'} |
            {column if isinstance(column, str) else column.key for column in STATEMENT_COLUMNS[model]}
    for model, source in STATEMENT_SOURCE.items()
}
QUARTER_ENDS = {(3, 31), (6, 30), (9, 30), (12, 31)}


def finite(value):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if isfinite(result) else None


def annual_periods(period):
    year = period.year if period.month == 12 else period.year - 1
    return [date(year - offset, 12, 31) for offset in (2, 1, 0)]


def required_periods(period):
    annual = annual_periods(period)
    return annual if period.month == 12 else annual + [period.replace(year=period.year - 1), period]


def trailing(values, period):
    if period.month == 12:
        return values[period]
    return values[date(period.year - 1, 12, 31)] + values[period] - values[period.replace(year=period.year - 1)]


def later_revisions(session, source, start, end, cutoff):
    if cutoff is None:
        return set()
    return set(session.exec(select(DataRevision.subject, DataRevision.business_date).where(
        DataRevision.source == source, DataRevision.business_date >= start, DataRevision.business_date <= end,
        DataRevision.captured_at >= cutoff,
    )))


def value_universe(session, day):
    stocks = _universe(session, day)
    industries = {code: _industry(stock.industry) for code, stock in stocks.items()}
    pool = {code: stock for code, stock in stocks.items()
            if industries[code] and not any(term in industries[code] for term in FINANCIAL_INDUSTRIES)}
    return pool, industries


def value_quotes(session, day, *, cutoff=None):
    pool, industries = value_universe(session, day)
    quotes, market_quoted = {}, 0
    columns = [getattr(StockDailyQuote, name) for name in QUOTE_FIELDS]
    query = select(StockDailyQuote.stock_code, *columns).where(StockDailyQuote.trade_date == day)
    revised = later_revisions(session, 'stock_quotes', day, day, cutoff)
    for code, close, amount, cap, pe in session.exec(query):
        if (code, day) in revised or code not in pool or any((finite(value) or 0) <= 0 for value in (close, amount, cap)):
            continue
        market_quoted += 1
        if (finite(pe) or 0) > 0:
            stock = pool[code]
            quotes[code] = {'code': code, 'name': stock.name, 'industry': industries[code],
                            'exchange': stock.exchange, 'close': close, 'market_cap': cap, 'pe_ttm': pe}
    return quotes, len(pool), market_quoted


def statement_rows(session, model, columns, stocks, start, end, *, cutoff=None):
    data = case((func.json_valid(model.data_json) == 1, model.data_json), else_='{}')
    fields = [func.json_extract(data, f'$.{column}') if isinstance(column, str) else column for column in columns]
    result = defaultdict(dict)
    revised = later_revisions(session, STATEMENT_SOURCE[model], start, end, cutoff)
    for codes in chunks(sorted(stocks), size=350):
        query = select(model.stock_code, model.end_date, model.f_ann_date, *fields).where(
            model.stock_code.in_(codes), model.end_date >= start, model.end_date <= end,
            model.f_ann_date <= end, func.json_extract(data, '$.report_type').in_(['1', '4', 1, 4]),
        )
        for code, period, announced, *values in session.exec(query):
            if (code, period) not in revised:
                result[code][period] = (announced, *map(finite, values))
    return result


def fundamentals(session, quotes, day, *, cutoff=None):
    start = date(day.year - 4, 12, 31)
    income = statement_rows(session, FinIncome, STATEMENT_COLUMNS[FinIncome], quotes, start, day, cutoff=cutoff)
    cash = statement_rows(session, FinCashflow, STATEMENT_COLUMNS[FinCashflow], quotes, start, day, cutoff=cutoff)
    balance = statement_rows(session, FinBalance, STATEMENT_COLUMNS[FinBalance], quotes,
                             day - timedelta(days=210), day, cutoff=cutoff)
    periods = Counter(period for code, rows in income.items() for period in rows
                      if period in cash.get(code, {}) and period in balance.get(code, {}))
    period = max((period for period, count in periods.items() if count >= len(quotes) * MIN_COVERAGE
                  and (period.month, period.day) in QUARTER_ENDS), default=None)
    if period is None:
        raise ValueError('利润表、现金流量表和资产负债表尚未覆盖足够的股票')
    expected = required_periods(period)
    eligible = [code for code in quotes if all(p in income.get(code, {}) and p in cash.get(code, {}) for p in expected)
                and period in balance.get(code, {})]
    if len(eligible) < len(quotes) * MIN_COVERAGE:
        raise ValueError('比较所需的历史财报覆盖不足')
    return period, income, cash, balance, eligible


def pull_adjusted_profits(source, dates, as_at, quotes, *, session, frames, cutoff=None):
    wanted = {f"{code}.{row['exchange']}": code for code, row in quotes.items()}
    as_of = as_at.isoformat()
    results = {}
    for period in dates:
        if period not in frames:
            frames[period] = normalize_profit_period(source, period)
        available = frames[period]
        results[period] = {
            code: (selected['profit_dedt'], date.fromisoformat(selected['announced_on']))
            for symbol, code in wanted.items() if symbol in available
            and (selected := profit_on(available[symbol], as_of)).get('profit_dedt') is not None
        }
    verify_profit_coverage(results, dates, quotes)
    for period in dates:
        save_profit_inputs(session, period, frames[period])
    if cutoff is not None:
        session.flush()
        for code, period in excluded_profits(session, dates, as_at, cutoff):
            results[period].pop(code, None)
        verify_profit_coverage(results, dates, quotes)
    return results


def verify_profit_coverage(results, dates, quotes):
    if sum(all(code in results[period] for period in dates) for code in quotes) < len(quotes) * MIN_COVERAGE:
        raise ValueError('扣非利润覆盖不足，已保留最近完整榜单')


def rank_value(quotes, adjusted, period, income, cash, balance, eligible):
    dates, annual = required_periods(period), annual_periods(period)
    priced, peers, rejected, financial_failures = {}, defaultdict(list), Counter(), {}
    diagnostic = {code: {'reason': 'adjusted_missing', 'metrics': {'close': quote['close'], 'pe_ttm': quote['pe_ttm']}}
                  for code, quote in quotes.items()}
    for code, quote in quotes.items():
        if any(code not in adjusted[day] for day in dates):
            rejected['adjusted_missing'] += 1
            continue
        earnings = {day: adjusted[day][code][0] for day in dates}
        history = [earnings[day] for day in annual]
        adjusted_ttm = trailing(earnings, period)
        diagnostic[code]['metrics'].update(adjusted_ttm=adjusted_ttm, min_profit=min(*history, adjusted_ttm))
        if min(*history, adjusted_ttm) <= 0:
            rejected['profit'] += 1
            financial_failures[code] = 'profit'
            diagnostic[code]['reason'] = 'profit'
            continue
        normalized = min(median(history), adjusted_ttm)
        pe = quote['market_cap'] / normalized
        if not isfinite(pe):
            continue
        peers[quote['industry']].append((code, pe))
        priced[code] = (history, adjusted_ttm, normalized, pe)

    qualified, quality = [], {}
    for code, (history, earnings, normalized, pe) in priced.items():
        quote = quotes[code]
        review = diagnostic[code]
        metrics = review['metrics']
        sample = [value for other_code, value in peers[quote['industry']] if code != other_code]
        reference = median(sample) if sample else None
        discount = 1 - pe / reference if reference else None
        metrics.update(normalized_pe=pe, normalized_profit=normalized, peer_count=len(sample), peer_pe=reference,
                       discount=discount)
        review['reason'] = 'statements_missing'
        if code not in eligible:
            rejected['statements_missing'] += 1
            continue
        flows = {d: cash[code][d][1] for d in dates}
        profits = {d: income[code][d][1] for d in dates}
        pretax = {d: income[code][d][2] for d in dates}
        if None in (*flows.values(), *profits.values(), *pretax.values()):
            rejected['statements_missing'] += 1
            continue
        operating_cash = trailing(flows, period)
        cash_coverage = operating_cash / earnings
        _, assets, debt, equity = balance[code][period]
        debt_ratio = debt / assets if None not in (assets, debt, equity) and min(assets, equity) > 0 else None
        profit, profit_before_tax = trailing(profits, period), trailing(pretax, period)
        other = sum(max(0, trailing({d: income[code][d][pos] or 0 for d in dates}, period)) for pos in (3, 4, 5))
        profit_ratio = earnings / profit if profit > 0 else None
        other_profit_ratio = other / profit_before_tax if profit_before_tax > 0 else None
        metrics.update(operating_cash_ttm=operating_cash, min_annual_cash=min(flows[d] for d in annual),
                       cash_coverage=cash_coverage, debt_ratio=debt_ratio,
                       adjusted_profit_ratio=profit_ratio, other_profit_ratio=other_profit_ratio)
        if min(flows[d] for d in annual) <= 0 or cash_coverage < RULES['min_cash_coverage']:
            rejected['cash'] += 1
            financial_failures[code] = 'cash'
            review['reason'] = 'cash'
            continue
        if debt_ratio is None or not 0 <= debt_ratio <= RULES['max_debt_ratio']:
            rejected['debt'] += 1
            if None not in (assets, debt, equity):
                financial_failures[code] = 'debt'
            review['reason'] = 'debt'
            continue
        if (profit <= 0 or earnings < profit * RULES['min_adjusted_profit_ratio'] or profit_before_tax <= 0
                or other > profit_before_tax * RULES['max_investment_ratio']):
            rejected['earnings_quality'] += 1
            financial_failures[code] = 'earnings_quality'
            review['reason'] = 'earnings_quality'
            continue
        if len(sample) < RULES['min_peer_count']:
            rejected['peers_missing'] += 1
            review['reason'] = 'peers_missing'
            continue
        spending = {d: cash[code][d][2] for d in dates}
        capex = trailing(spending, period) if None not in spending.values() else None
        baseline = date(period.year - 1, period.month, period.day)
        prev = adjusted.get(baseline, {}).get(code)
        growth = adjusted[period][code][0] / prev[0] - 1 if prev and prev[0] > 0 else None
        last_disclosed = max(income[code][period][0], cash[code][period][0], balance[code][period][0], adjusted[period][code][1])
        row = {**quote, 'normalized_pe': pe, 'peer_pe': reference, 'peer_count': len(sample), 'discount': discount,
                          'annual_adjusted': history, 'adjusted_ttm': earnings, 'normalized_profit': normalized,
                          'operating_cash_ttm': operating_cash, 'cash_coverage': cash_coverage, 'capex_ttm': capex,
                          'debt_ratio': debt / assets, 'other_profit_ratio': other / profit_before_tax,
                          'adjusted_yoy': growth, 'announced_on': str(last_disclosed)}
        quality[code] = row
        if discount >= RULES['min_discount']:
            qualified.append(row)
            review['reason'] = 'qualified'
        else:
            rejected['discount'] += 1
            review['reason'] = 'discount'
    qualified.sort(key=lambda row: (row['normalized_pe'], row['code']))
    for rank, row in enumerate(qualified, 1):
        row['value_rank'] = rank
    valuation_basis = {code: [quotes[code]['industry'], values[2], values[3]] for code, values in priced.items()}
    return qualified, dict(rejected), valuation_basis, quality, financial_failures, diagnostic


def save_snapshot(session, sessions, *, recovered=False, revision_id=None, profit_frames=None):
    day = sessions[-1]
    if revision_id is None:
        revision_id = latest_source_revision(session)
    cutoff = cutoff_for(day) if recovered else None
    quotes, universe, market_quoted = value_quotes(session, day, cutoff=cutoff)
    if not quotes or market_quoted < universe * MIN_COVERAGE:
        raise ValueError('最近交易日的估值行情覆盖不足')
    period, income, cash, balance, eligible = fundamentals(session, quotes, day, cutoff=cutoff)
    source = TushareClient(settings.tushare_token)
    adjusted = pull_adjusted_profits(source, required_periods(period), day, quotes, session=session,
                                     frames=profit_frames if profit_frames is not None else {}, cutoff=cutoff)
    items, rejected, basis, quality, financial_failures, diagnostic = rank_value(
        quotes, adjusted, period, income, cash, balance, set(eligible))
    result = {'date': str(day), 'report_period': str(period), 'annual_periods': [str(p) for p in annual_periods(period)],
              'rules': RULES, 'coverage': {'universe': universe, 'market_quoted': market_quoted,
                                          'quoted': len(quotes), 'normalized': len(basis), 'qualified': len(items),
                                          'rejected': rejected}, 'items': items}
    result['valuation_basis'] = basis
    result['diagnostic'] = diagnostic
    rules = active_threshold(session, day)
    repair = build_repair(session, sessions, period, items, quality, basis, min_relative_return=rules, recovered=recovered,
                          financial_failures=financial_failures)
    result['repair'] = repair
    result['recovered'] = recovered
    timestamp = utc_now()
    if not recovered:
        repair['study_codes'] = study_plan(day, repair)
    record, changed = append_snapshot(session, day, result, timestamp)
    session.flush()
    # The snapshot used the adjusted-profit inputs just ingested. Other source updates that
    # arrived after the input reads still need a separate check.
    latest, first_unread = session.exec(select(func.max(DataRevision.id), func.min(case(
        (DataRevision.source != PROFIT_SOURCE, DataRevision.id)))).where(DataRevision.id > revision_id)).one()
    checked_revision = first_unread - 1 if first_unread is not None else (latest or revision_id)
    mark_revision_check(session, day, checked_revision)
    if not changed:
        session.commit()
        record_progress(skipped=1, confirmed_skip=True, message=f'{day} 估值证据相同，沿用快照 v{record.version}')
        return json.loads(record.payload_json)
    if record.version == 1 and not recovered and (any(row['first_signal'] for row in repair['items']) or repair.get('closed')):
        save_value_reminders(session, day, repair, timestamp)
    session.commit()
    record_progress(succeeded=1, written_rows=len(items),
                    message=f'{day} {"补齐" if recovered else "保存"}价值快照 v{record.version}，{len(items)} 只')
    return result


def disclosed_by(statement, day):
    published = str(statement.get('cached_f_ann_date', statement.get('f_ann_date')) or '')
    if len(published) == 8 and published.isascii() and published.isdigit():
        published = f'{published[:4]}-{published[4:6]}-{published[6:]}'
    try:
        return str(statement.get('report_type')) in ('1', '4') and date.fromisoformat(published) <= day
    except ValueError:
        return False


def has_relevant_revision(session, saved, sessions, revision_id, cursor):
    day = sessions[-1]
    revision = DataRevision
    review = select(revision).where(revision.id <= revision_id, revision.business_date <= day,
        revision.business_date >= date(day.year - 4, 12, 31),
        revision.source.in_(('stock_quotes', 'stock_factors', PROFIT_SOURCE, *STATEMENT_FIELDS)))
    if cursor is not None:
        review = review.where(revision.id > cursor.revision_id)
    else:
        review = review.where(revision.captured_at >= saved.generated_at)
    rows = session.exec(review.order_by(revision.id)).all()
    if not rows:
        return False
    payload = json.loads(saved.payload_json)
    report = date.fromisoformat(payload['report_period'])
    reports = set(required_periods(report))
    repair_days = set(sessions[-(LOOKBACK + 1):])
    repair_codes = payload.get('valuation_basis', {})
    stocks, _ = value_universe(session, day)
    for row in rows:
        source, period = row.source, row.business_date
        if row.subject not in stocks:
            continue
        before, after = json.loads(row.before_json), json.loads(row.after_json)
        if source == 'stock_quotes' and period == day:
            fields = QUOTE_FIELDS
        elif source in ('stock_quotes', 'stock_factors'):
            if period not in repair_days or row.subject not in repair_codes:
                continue
            fields = ('close', 'amount') if source == 'stock_quotes' else ('factor',)
        elif source == PROFIT_SOURCE:
            if period not in reports or not published_profit_by(after, day.isoformat()):
                continue
            fields = ('profit_dedt', 'announced_on')
        else:
            possible_report = (period >= report and period >= day - timedelta(days=210)
                               and (period.month, period.day) in QUARTER_ENDS)
            if not possible_report and (period not in reports or source == 'financial_balance'):
                continue
            if not (disclosed_by(before, day) or disclosed_by(after, day)):
                continue
            fields = STATEMENT_FIELDS[source]
        if any(before.get(field) != after.get(field) for field in fields):
            return True
    return False


def refresh_revised_snapshots(session, sessions, revision_id, profit_frames):
    # Keep the usual scheduled run bounded even if several archived dates were corrected together.
    for offset in range(1, min(RECOVERY_SESSIONS, len(sessions)) + 1):
        day = sessions[-offset]
        audited = session.get(StrategyValueRevisionCheck, day)
        if audited is not None and audited.revision_id >= revision_id:
            continue
        saved = snapshot_record(session, day)
        if saved is None:
            continue
        window = sessions[:len(sessions) - offset + 1]
        if not has_relevant_revision(session, saved, window, revision_id, audited):
            mark_revision_check(session, day, revision_id)
            session.commit()
            continue
        try:
            result = save_snapshot(session, window, revision_id=revision_id, profit_frames=profit_frames)
        except (ValueError, RuntimeError) as error:
            session.rollback()
            record_progress(deferred=1, message=f'{day} 修订重算待重试：{error}', unit='交易日')
            return None
        return result if offset == 1 else None
    return None


def gap_days(session, sessions):
    window = sessions[-RECOVERY_SESSIONS:]
    if not window:
        return []
    first = session.exec(select(func.min(StrategyValueSnapshot.trade_date))).one()
    existing = set(session.exec(select(StrategyValueSnapshot.trade_date).where(StrategyValueSnapshot.trade_date.in_(window))))
    return [day for day in window if day not in existing and (day == window[-1] or first is not None and day > first)]


@tracked_job('strategy-value')
def generate_value_snapshot(session, *, refresh=False, catch_up=False):
    selected, sessions = _selection(session, None, None, None, history_days=0)
    if selected['status'] != 'ready' or selected['date'] != selected['latest_closed']:
        raise ValueError('最近交易日的官方日历或收盘行情尚未齐备')
    day = sessions[-1]
    revision_id = latest_source_revision(session)
    profit_frames = {}
    saved = None if refresh else snapshot_record(session, day)
    result = json.loads(saved.payload_json) if saved else None
    if catch_up:
        for missing in gap_days(session, sessions):
            if missing == day:
                continue
            try:
                save_snapshot(session, sessions[:sessions.index(missing) + 1], recovered=True, revision_id=revision_id,
                              profit_frames=profit_frames)
            except ValueError as error:
                session.rollback()
                record_progress(deferred=1, message=f'{missing} 缺口待补齐：{error}', unit='交易日')
    if result is not None:
        record_progress(skipped=1, confirmed_skip=True, message='已存在最近交易日完整快照')
    else:
        recovered = bool(catch_up and day < utc_now().astimezone(SH).date()
                         and session.get(StrategyValueSnapshot, day) is None)
        result = save_snapshot(session, sessions, recovered=recovered, revision_id=revision_id, profit_frames=profit_frames)
    revised = refresh_revised_snapshots(session, sessions, latest_source_revision(session), profit_frames) if catch_up else None
    return revised if revised is not None else result


def recent_gaps(session):
    local = utc_now().astimezone(SH)
    day = local.date()
    cutoff = day if (local.hour, local.minute) >= (21, 30) else day - timedelta(days=1)
    cached = EtfService().cached_trade_dates(cutoff - timedelta(days=14), cutoff)
    return [str(gap) for gap in gap_days(session, sorted(set(cached[0])))] if cached else None


def read_value_snapshot(session, target, page, version=None):
    dates = session.exec(select(StrategyValueSnapshot.trade_date).order_by(StrategyValueSnapshot.trade_date.desc()).limit(90)).all()
    run = RuntimeStore().read('job-strategy-value') or {}
    missing = recent_gaps(session) if target is None else None
    messages = run.get('deferred_items', []) + run.get('errors', [])
    context = {'dates': [str(p) for p in dates], 'update_failed': run.get('status') == 'error',
               'missing_dates': missing, 'gap_notes': [text for text in messages if any(text.startswith(day) for day in missing or [])]}
    day = target or (dates[0] if dates else None)
    row = snapshot_record(session, day, version)
    if row is None:
        return {**context, 'status': 'snapshot_missing', 'date': str(day) if day else None,
                'versions': version_options(session, day) if day else []}
    snapshot = json.loads(row.payload_json)
    items = snapshot['items']
    total = len(items)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    begin = (page - 1) * PAGE_SIZE
    visible = items[begin:begin + PAGE_SIZE]
    # Old snapshots also contain the joint strategy results. Keep the original archive on disk.
    for item in visible:
        item.pop('momentum', None)
    coverage = snapshot['coverage']
    coverage.pop('signal_covered', None)
    basis = {key: snapshot[key] for key in ('date', 'report_period', 'annual_periods', 'rules')}
    repair = snapshot.get('repair', {'ready': False, 'items': []})
    redacted = {
        key: [{field: ({column: amount for column, amount in value.items() if column != 'peers'}
                       if field == 'entry_basis' and value else value) for field, value in item.items()
               if field not in ('control', 'confirmation_control', 'hit', 'stalled_days')}
              for item in repair.get(key, [])]
        for key in ('items', 'closed')
    }
    return {**context, **basis, 'coverage': coverage, 'status': 'ready', 'generated_at': utc(row.generated_at).isoformat(),
            'version': row.version, 'versions': version_options(session, day),
            'total': total, 'page': page, 'pages': pages, 'recovered': snapshot.get('recovered', False),
            'repair': {'ready': repair['ready'], 'evaluated': repair.get('evaluated', 0), 'pool': repair.get('pool', 0),
                       **redacted, 'policy': policy_status(session, day)},
            'items': [{'rank': i, **item} for i, item in enumerate(visible, begin + 1)]}

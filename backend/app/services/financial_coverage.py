"""Identify missing cached reports that are needed for peer comparisons."""
from collections import Counter
from datetime import date

from sqlalchemy import func
from sqlmodel import select

from ..models import FinIncome, RecentView, ReviewObservation, Stock, WatchlistItem
from .financial_service import FinancialService
from .review_records import chunks


def relevant_industries(session):
    wanted = set(session.exec(select(WatchlistItem.stock_code)).all())
    wanted.update(session.exec(select(RecentView.stock_code).order_by(RecentView.viewed_at.desc()).limit(30)).all())
    wanted.update(session.exec(select(ReviewObservation.stock_code)
                               .order_by(ReviewObservation.created_at.desc()).limit(30)).all())
    counts = Counter()
    for codes in chunks(sorted(wanted)):
        counts.update(session.exec(select(Stock.industry).where(Stock.code.in_(codes), Stock.industry != '')).all())
    mapped = [industry for industry, _ in counts.most_common()
              if industry and industry.strip().lower() not in ('', 'none', 'nan', '未知') and '银行' not in industry]
    return mapped[:5]


def latest_cached_period(session, today):
    return session.exec(
        select(FinIncome.end_date).where(FinIncome.end_date <= today)
        .group_by(FinIncome.end_date).having(func.count() >= 5)
        .order_by(FinIncome.end_date.desc()).limit(1)
    ).first()


def coverage_plan(session, industries, period):
    prior_year = period.replace(year=period.year - 1)
    expected = {period, prior_year}
    if period.month != 3:
        expected.update(FinancialService._previous_quarter(end) for end in (period, prior_year))
    earliest = min(expected)
    stocks = session.exec(select(Stock).where(Stock.industry.in_(industries)).order_by(Stock.code)).all()
    reports = session.exec(select(FinIncome).join(Stock, Stock.code == FinIncome.stock_code).where(
        Stock.industry.in_(industries), FinIncome.end_date.in_(expected)
    )).all()
    available = {(row.stock_code, row.end_date) for row in reports if FinancialService._is_cumulative(row)}
    summaries = {industry: {'industry': industry, 'eligible': 0, 'complete': 0} for industry in industries}
    missing = []
    for stock in stocks:
        # 比较覆盖指标要求上市时点覆盖所需报告期，避免反复补抓上市前财报。
        if stock.list_date and stock.list_date > earliest:
            continue
        summary = summaries[stock.industry]
        summary['eligible'] += 1
        gaps = sorted(end for end in expected if (stock.code, end) not in available)
        if gaps:
            missing.append((stock.code, stock.industry, gaps))
        else:
            summary['complete'] += 1
    missing.sort(key=lambda row: (industries.index(row[1]), len(row[2]), row[0]))
    return list(summaries.values()), missing

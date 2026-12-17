"""Calendar-contiguous paper returns. Never change production parameters from display statistics."""
from datetime import timedelta
import json

from sqlmodel import select

from ..models import StrategyPortfolioDay


def window_stats(series, n):
    if len(series) <= n:
        return dict(window=n, state='short', available=max(0, len(series)-1))
    rows = series[-(n+1):]
    if any(not row or row.get('issues') or row.get('daily', {}).get('stale') or
           not row.get('daily', {}).get('equity') or not row.get('benchmark', {}).get('equity')
           for row in rows):
        return dict(window=n, state='gap')
    strategy = [row['daily']['equity'] for row in rows]
    index = [row['benchmark']['equity'] for row in rows]
    peak, worst = strategy[0], 0
    losing = longest = 0
    for a, b in zip(strategy, strategy[1:]):
        peak = max(peak, b)
        worst = min(worst, b / peak - 1)
        losing = losing + 1 if b < a else 0
        longest = max(longest, losing)
    return dict(window=n, state='ready', excess=round((strategy[-1]/strategy[0] - index[-1]/index[0])*100, 3),
                drawdown=round(worst*100, 3), streak=longest)


def rolling(session, through, calendar):
    cached = calendar(through - timedelta(days=160), through)
    if not cached:
        return [dict(window=n, state='gap') for n in (20, 60)]
    dates = sorted({d for d in cached[0] if d <= through})[-61:]
    data = {r.trade_date: json.loads(r.payload_json) for r in session.exec(
        select(StrategyPortfolioDay).where(StrategyPortfolioDay.trade_date.in_(dates)))}
    if not data or not dates or dates[-1] != through or through not in data:
        return [dict(window=n, state='gap') for n in (20, 60)]
    series = [data.get(d) for d in dates if d >= min(data)]
    return [window_stats(series, n) for n in (20, 60)]

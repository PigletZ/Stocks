"""A forward paper portfolio formed from the first five frozen short signals."""
from dataclasses import dataclass
from decimal import Decimal

from .strategy_execution import HORIZON, ROUND_TRIP_COST_PCT, adjusted_close, closing_fill, opening_fill


SLOTS = 5
FEE = ROUND_TRIP_COST_PCT / 200
MISSING_QUOTE = (None, None, None)


@dataclass
class Position:
    units: Decimal
    expires: int
    mark: Decimal


def observation_portfolio(signals, days, quotes, bars):
    cash = peak = Decimal(1)
    positions = {}
    history = []
    totals = dict.fromkeys(('buys', 'sells', 'buy_locked', 'exit_delayed', 'unavailable', 'repeated', 'full'), 0)
    for i, day in enumerate(days):
        daily = dict.fromkeys(totals, 0)
        if i:
            previous = days[i - 1]
            slots_open = SLOTS - len(positions)
            budget = cash / max(1, slots_open)
            previous_equity = cash + sum(pos.units * pos.mark for pos in positions.values())
            budget = min(budget, previous_equity / SLOTS)
            for code in signals.get(previous, ()):
                if code in positions:
                    daily['repeated'] += 1
                elif len(positions) >= SLOTS or budget <= 0:
                    daily['full'] += 1
                else:
                    own = quotes.get(code, {})
                    state, opening = opening_fill(bars.get((code, day)), own.get(day, MISSING_QUOTE),
                                                  adjusted_close(own.get(previous, MISSING_QUOTE)))
                    if opening is None:
                        daily['buy_locked' if state == 'locked' else 'unavailable'] += 1
                        continue
                    positions[code] = Position(budget / (opening * (1 + FEE)), i + HORIZON - 1, opening)
                    cash = max(Decimal(0), cash - budget)
                    daily['buys'] += 1
        stale = 0
        for code, position in list(positions.items()):
            quote = quotes.get(code, {}).get(day, MISSING_QUOTE)
            if i >= position.expires:
                state, price = closing_fill(bars.get((code, day)), quote, position.mark)
                if state == 'simulated':
                    cash += position.units * price * (1 - FEE)
                    del positions[code]
                    daily['sells'] += 1
                    continue
                daily['exit_delayed'] += 1
            close = adjusted_close(quote)
            if close is None:
                stale += 1
            else:
                position.mark = close
        invested = sum(pos.units * pos.mark for pos in positions.values())
        equity = cash + invested
        peak = max(peak, equity)
        for key, count in daily.items():
            totals[key] += count
        history.append({'date': str(day), 'equity': float(equity), 'cash_pct': float(cash / equity * 100),
                        'invested_pct': float(invested / equity * 100), 'drawdown_pct': float((equity / peak - 1) * 100),
                        'positions': len(positions), 'stale': stale, **daily})
    return {'slots': SLOTS, 'days': history, 'totals': totals,
            'net_return_pct': (history[-1]['equity'] - 1) * 100 if history else None,
            'max_drawdown_pct': min((row['drawdown_pct'] for row in history), default=None)}

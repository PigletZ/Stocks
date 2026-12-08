"""Advance a paper portfolio using a fixed slice of each frozen ranking."""
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from .strategy_execution import HORIZON, ROUND_TRIP_COST_PCT, adjusted_close, closing_fill, opening_fill


SLOTS = 5
FEE = ROUND_TRIP_COST_PCT / 200
MISSING_QUOTE = (None, None, None)


@dataclass
class Position:
    units: Decimal
    expires: int
    mark: Decimal
    mark_on: Optional[str] = None
    mark_source: Optional[str] = None


@dataclass
class Portfolio:
    cash: Decimal = Decimal(1)
    peak: Decimal = Decimal(1)
    session_no: int = -1
    positions: dict = field(default_factory=dict)

    def dump(self):
        return {'cash': str(self.cash), 'peak': str(self.peak), 'session_no': self.session_no, 'positions': {
            code: {'units': str(pos.units), 'expires': pos.expires, 'mark': str(pos.mark),
                   'mark_on': pos.mark_on, 'mark_source': pos.mark_source}
            for code, pos in self.positions.items()
        }}

    @classmethod
    def restore(cls, state, last_valid_close=None):
        return cls(Decimal(state['cash']), Decimal(state['peak']), state['session_no'], {
            code: Position(Decimal(pos['units']), pos['expires'], Decimal(pos['mark']),
                           pos.get('mark_on') or last_valid_close, pos.get('mark_source') or ('close' if last_valid_close else None))
            for code, pos in state['positions'].items()
        })


COUNTERS = ('buys', 'sells', 'buy_locked', 'exit_delayed', 'unavailable', 'repeated', 'full')


def advance_day(portfolio, day, previous, signals, quotes, bars, limits, suspended=()):
    portfolio.session_no += 1
    current = portfolio.session_no
    positions = portfolio.positions
    daily = dict.fromkeys(COUNTERS, 0)
    events = []
    equity_before = portfolio.cash + sum(pos.units * pos.mark for pos in positions.values())
    budget = min(portfolio.cash / max(1, SLOTS - len(positions)), equity_before / SLOTS)
    for code in signals:
        if code in positions:
            daily['repeated'] += 1
            events.append({'code': code, 'action': 'repeated'})
            continue
        if len(positions) >= SLOTS or budget <= 0:
            daily['full'] += 1
            events.append({'code': code, 'action': 'full'})
            continue
        if code in suspended:
            events.append({'code': code, 'action': 'buy_suspended'})
            continue
        own = quotes.get(code, {})
        official = limits.get((code, day))
        state, opening = opening_fill(bars.get((code, day)), own.get(day, MISSING_QUOTE),
                                      adjusted_close(own.get(previous, MISSING_QUOTE)), official)
        if opening is None:
            daily['buy_locked' if state == 'locked' else 'unavailable'] += 1
            events.append({'code': code, 'action': 'buy_locked' if state == 'locked' else 'buy_unavailable',
                           'official': bool(official)})
            continue
        positions[code] = Position(budget / (opening * (1 + FEE)), current + HORIZON - 1, opening, str(day), 'open')
        portfolio.cash = max(Decimal(0), portfolio.cash - budget)
        daily['buys'] += 1
        events.append({'code': code, 'action': 'buy', 'price': float(opening), 'cash_change': float(-budget), 'official': bool(official)})
    stale = 0
    for code, position in list(positions.items()):
        quote = quotes.get(code, {}).get(day, MISSING_QUOTE)
        if current >= position.expires:
            official = limits.get((code, day))
            state, price = ('exit_suspended', None) if code in suspended else closing_fill(
                bars.get((code, day)), quote, position.mark, official)
            if state == 'simulated':
                proceeds = position.units * price * (1 - FEE)
                portfolio.cash += proceeds
                del positions[code]
                daily['sells'] += 1
                events.append({'code': code, 'action': 'sell', 'price': float(price),
                               'cash_change': float(proceeds), 'official': bool(official)})
                continue
            daily['exit_delayed'] += 1
            events.append({'code': code, 'action': state, 'phase': 'exit', 'official': bool(official)})
        close = adjusted_close(quote)
        if close is None:
            stale += 1
        else:
            position.mark = close
            position.mark_on = str(day)
            position.mark_source = 'close'
    invested = sum(pos.units * pos.mark for pos in positions.values())
    equity = portfolio.cash + invested
    portfolio.peak = max(portfolio.peak, equity)
    return {'date': str(day), 'equity': float(equity), 'cash_pct': float(portfolio.cash / equity * 100),
            'invested_pct': float(invested / equity * 100), 'drawdown_pct': float((equity / portfolio.peak - 1) * 100),
            'positions': len(positions), 'stale': stale, 'events': events, **daily}


def portfolio_summary(rows, *, started_on=None, peak_drawdown=None):
    return {'slots': SLOTS, 'days': rows, 'started_on': started_on,
            'totals': {key: sum(row[key] for row in rows) for key in COUNTERS},
            'net_return_pct': (rows[-1]['equity'] - 1) * 100 if rows else None,
            'max_drawdown_pct': peak_drawdown if peak_drawdown is not None
            else min((row['drawdown_pct'] for row in rows), default=None)}


def observation_portfolio(signals, days, quotes, bars):
    portfolio = Portfolio()
    rows = []
    for i, day in enumerate(days):
        previous = days[i - 1] if i else None
        rows.append(advance_day(portfolio, day, previous, signals.get(previous, ()), quotes, bars, {}))
    return portfolio_summary(rows, started_on=str(days[0]) if days else None)

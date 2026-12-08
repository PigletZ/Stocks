"""Simulated next-open entries and dated closing exits for value repair alerts."""
from collections import defaultdict
from statistics import mean, median

from .strategy_discovery import _history
from .strategy_execution import ROUND_TRIP_COST_PCT, adjusted_close, closing_fill, opening_data, opening_fill
from .strategy_observation_portfolio import MISSING_QUOTE
from .strategy_price_limits import daily_limits


MIN_CONTROL = 3
FEE = ROUND_TRIP_COST_PCT / 200


class RepairExecution:
    def __init__(self, session, codes, windows):
        endpoints = sorted({day for window in windows for day in window})
        fill_days = sorted({day for _, entry, end in windows for day in (entry, end)})
        self.quotes = _history(session, codes, endpoints) if endpoints else {}
        self.bars, _ = opening_data(session, codes, fill_days, ()) if fill_days else ({}, {})
        self.limits = daily_limits(session, fill_days, codes)
        self.results = {}

    def fill(self, code, window):
        key = code, window
        if key not in self.results:
            self.results[key] = self.calculate_fill(code, window)
        return self.results[key]

    def calculate_fill(self, code, window):
        signal, entry, end = window
        own = self.quotes.get(code, {})
        entry_limit = self.limits.get((code, entry))
        if not entry_limit:
            return 'limit_missing', None
        state, opening = opening_fill(self.bars.get((code, entry)), own.get(entry, MISSING_QUOTE),
                                      adjusted_close(own.get(signal, MISSING_QUOTE)), entry_limit)
        if opening is None:
            return state, None
        exit_limit = self.limits.get((code, end))
        if not exit_limit:
            return 'limit_missing', None
        state, close = closing_fill(self.bars.get((code, end)), own.get(end, MISSING_QUOTE), None, exit_limit)
        if close is None:
            return state, None
        return 'ready', float(close * (1 - FEE) / (opening * (1 + FEE)) - 1)

    def compare(self, code, peers, window):
        state, net = self.fill(code, window)
        if net is None:
            return {'state': state}
        controls = [value for peer in peers if (value := self.fill(peer, window)[1]) is not None]
        if len(controls) < MIN_CONTROL or len(controls) < .8 * len(peers):
            return {'state': 'peer_missing', 'net': net}
        peer_net = median(controls)
        return {'state': 'ready', 'net': net, 'peer': peer_net, 'excess': net - peer_net}


def summarize_fills(rows):
    counts = dict.fromkeys(('ready', 'pending', 'locked', 'exit_locked', 'unavailable', 'limit_missing', 'peer_missing'), 0)
    daily = defaultdict(list)
    filled_days = defaultdict(list)
    for row in rows:
        fill = row['execution']
        counts[fill['state']] += 1
        if 'net' in fill:
            filled_days[row['day']].append(fill['net'])
        if fill['state'] == 'ready':
            daily[row['day']].append(fill)

    def average(key):
        return mean(mean(row[key] for row in values) for values in daily.values()) if daily else None

    return {**counts, 'days': len(daily), 'filled': sum(map(len, filled_days.values())),
            'average_net_return': mean(map(mean, filled_days.values())) if filled_days else None,
            'average_matched_return': average('net'), 'average_peer_return': average('peer'), 'average_excess': average('excess'),
            'cost_pct': float(ROUND_TRIP_COST_PCT)}

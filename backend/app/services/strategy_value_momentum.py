"""Annotate value candidates using their date-specific short-term rules."""
from .price_basis import positive_decimal
from .strategy_discovery import _checks, _classification, _history, _metrics, _universe
from .strategy_index_confirmation import confirmation, index_contexts
from .strategy_rules import DEFAULT_RULES, as_of, compile_rules, timeline, version_view


SIGNAL_ORDER = {'candidate': 0, 'near': 1, 'recent_holding': 2, 'extended': 3}
SIGNAL_DAYS = 5


def _keeps_breakout(current, recent, rules, quotes, latest):
    if not recent or not _checks(current, rules)['average_distance']:
        return False
    day, previous = recent
    factor_today = positive_decimal(quotes[latest][2])
    factor_then = positive_decimal(quotes[day][2])
    close = positive_decimal(current['close'])
    return bool(factor_today and factor_then and close
                and close * factor_today > previous['breakout_level'] * factor_then)


def value_signals(session, items, sessions):
    width = DEFAULT_RULES['history_days'] + 1
    days = sessions[-SIGNAL_DAYS:]
    versions = timeline(session)
    latest = days[-1]
    latest_version = version_view(as_of(versions, latest))['version']
    if not items:
        return {}, latest_version, [str(day) for day in days], 0
    history = _history(session, [row['code'] for row in items], sessions[-(width + SIGNAL_DAYS - 1):])
    configs = []
    for index in range(max(width - 1, len(sessions) - SIGNAL_DAYS), len(sessions)):
        day = sessions[index]
        window = sessions[index - width + 1:index + 1]
        version = version_view(as_of(versions, day))
        configs.append((day, window, compile_rules(version['parameters']), _universe(session, day)))
    indices = index_contexts(session, sessions[-width:])
    signals, covered = {}, 0
    for item in items:
        code = item['code']
        quotes = history.get(code, {})
        recent, current = None, None
        for day, window, rules, universe in configs:
            metrics = _metrics(quotes, window) if code in universe else None
            if metrics is None:
                continue
            state = _classification(metrics, _checks(metrics, rules), rules)
            if day == latest:
                current = (state, metrics, rules)
            elif state == 'candidate':
                recent = (day, metrics)
        if current is None:
            continue
        covered += 1
        state, metrics, rules = current
        basis_day, basis = latest, metrics
        if state == 'not_matched' and _keeps_breakout(metrics, recent, rules, quotes, latest):
            state = 'recent_holding'
            basis_day, basis = recent
        if state not in SIGNAL_ORDER:
            continue
        index = confirmation(indices[item['exchange']], metrics['daily_change_pct'])
        signals[code] = {'state': state, 'date': str(basis_day),
                         'day_change': float(metrics['daily_change_pct']),
                         'amount_multiple': float(metrics['amount_multiple']),
                         'distance': float(metrics['average_distance_pct']),
                         'breakout_level': float(basis['breakout_level'] * positive_decimal(quotes[basis_day][2])
                                                 / positive_decimal(quotes[latest][2])),
                         'index_status': index['status']}
    return signals, latest_version, [str(day) for day in days], covered

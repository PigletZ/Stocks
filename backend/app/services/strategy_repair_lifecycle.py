"""Track why an observed valuation repair was closed."""
from datetime import date
from math import isfinite
from statistics import median


FOLLOW_DAYS = 110
CLOSED_HISTORY_DAYS = 90
ENTRY_FIELDS = ('discount', 'normalized_profit', 'normalized_pe', 'peer_pe', 'market_cap', 'close')
MIN_FIXED_PEERS = 5


def entry_basis(company, day, peers=None):
    if not company or not all(isinstance(company.get(key), (int, float)) and isfinite(company[key]) for key in ENTRY_FIELDS):
        return None
    if any(company[key] <= 0 for key in ENTRY_FIELDS[1:]):
        return None
    return {'date': day, 'industry': company.get('industry'), 'peers': peers or {},
            **{key: company[key] for key in ENTRY_FIELDS}}


def compare_fixed_peers(starting, current, basis):
    if not starting or not current or starting.get('industry') != current['industry']:
        return None
    cohort = starting.get('peers', {})
    pairs = [(original, basis[code][2]) for code, original in cohort.items()
             if code in basis and basis[code][0] == starting['industry']]
    if len(pairs) < MIN_FIXED_PEERS or len(pairs) < .8 * len(cohort):
        return None
    old_pe, new_pe = (median(pair[i] for pair in pairs) for i in range(2))
    reference_profit = starting['normalized_profit']
    market_cap, profit = current['market_cap'], current['normalized_profit']
    discounts = [
        1 - starting['market_cap'] / reference_profit / old_pe,
        1 - market_cap / reference_profit / old_pe,
        1 - market_cap / profit / old_pe,
        1 - market_cap / profit / new_pe,
    ]
    return {'start_discount': discounts[0], 'current_discount': discounts[-1],
            'price_effect': discounts[0] - discounts[1], 'profit_effect': discounts[1] - discounts[2],
            'peer_effect': discounts[2] - discounts[3], 'peer_pe_before': old_pe, 'peer_pe_now': new_pe,
            'matched': len(pairs), 'total': len(cohort)}


def close_repair(row, prior, current, day, *, consecutive, recovered):
    row['stalled_days'] = 0
    if prior is None or recovered:
        return None
    starting = row['entry_basis']
    reason = None
    if row['risk'] == 'fundamentals':
        reason = 'financial'
    elif starting and current and row.get('fixed_peers'):
        evidence = row['fixed_peers']
        discount = evidence['current_discount']
        initial = evidence['start_discount']
        narrowing = initial - discount
        if (narrowing >= .10 and discount <= max(.10, initial * .5) and
                current['normalized_profit'] >= starting['normalized_profit'] and
                current['close'] > starting['close'] and evidence['price_effect'] >= narrowing * .5):
            reason = 'completed'
        elif row['confirmed_on'] and not row['hit'] and discount >= initial - .02:
            row['stalled_days'] = (prior.get('stalled_days', 0) if consecutive else 0) + 1
            if row['stalled_days'] >= 3:
                reason = 'interrupted'
    if reason is None and (day - date.fromisoformat(row['first_signal'])).days >= FOLLOW_DAYS:
        reason = 'expired'
    return reason

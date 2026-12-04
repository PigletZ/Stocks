"""Track why an observed valuation repair was closed."""
from datetime import date
from math import isfinite


FOLLOW_DAYS = 110
CLOSED_HISTORY_DAYS = 90
ENTRY_FIELDS = ('discount', 'normalized_profit', 'normalized_pe', 'peer_pe', 'market_cap', 'close')
END_LABELS = {
    'completed': '折价明显收窄，股价贡献达到判定条件',
    'interrupted': '连续三次可比收盘重新接近原折价',
    'financial': '盈利或财务质量依据转弱',
    'expired': '达到跟踪期限',
}


def entry_basis(company, day):
    if not company or not all(isinstance(company.get(key), (int, float)) and isfinite(company[key]) for key in ENTRY_FIELDS):
        return None
    if any(company[key] <= 0 for key in ENTRY_FIELDS[1:]):
        return None
    return {'date': day, **{key: company[key] for key in ENTRY_FIELDS}}


def close_repair(row, prior, current, day, *, consecutive, recovered):
    row['stalled_days'] = 0
    if prior is None:
        return None
    starting = row['entry_basis']
    reason = None
    if row['risk'] == 'fundamentals':
        reason = 'financial'
    elif starting and current and current['industry'] == prior['industry']:
        discount = current['discount']
        narrowing = starting['discount'] - discount
        price_contribution = ((current['market_cap'] / starting['normalized_profit'] - starting['normalized_pe'])
                              / starting['peer_pe'])
        if (narrowing >= .10 and discount <= max(.10, starting['discount'] * .5) and
                current['normalized_profit'] >= starting['normalized_profit'] and
                current['close'] > starting['close'] and price_contribution >= narrowing * .5):
            reason = 'completed'
        elif row['confirmed_on'] and not row['hit'] and discount >= starting['discount'] - .02:
            row['stalled_days'] = (prior.get('stalled_days', 0) if consecutive else 0) + 1
            if row['stalled_days'] >= 3:
                reason = 'interrupted'
    if reason is None and (day - date.fromisoformat(row['first_signal'])).days >= FOLLOW_DAYS:
        reason = 'expired'
    return reason if not recovered else None

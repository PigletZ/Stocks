"""Return volume in shares when the amount corroborates the scale. Never mutate ORM rows."""
from math import isfinite


def daily_volume(bar, quote):
    volume = bar.volume
    amount = quote.amount if quote else None
    if (bar.adjusted or not amount or not volume or not bar.low or not bar.high or
            not all(isfinite(x) and x > 0 for x in (bar.low, bar.high, amount, volume)) or
            bar.high < bar.low or not quote.close or abs(quote.close - bar.close) > .01):
        return volume, 'unknown'
    # The daily feed rounds turnover. Never guess on an ambiguous or inconsistent bar.
    unit_price = amount / volume
    fits = [n for n in (1, 100) if bar.low * .99 <= unit_price / n <= bar.high * 1.01]
    if len(fits) != 1:
        return volume, 'unknown'
    return volume * fits[0], 'converted' if fits[0] == 100 else 'shares'

"""Trading-session slots for the quota-limited 30-minute monitor."""
from datetime import date, datetime, time, timedelta, timezone


SH = timezone(timedelta(hours=8))
HALF_HOUR_ENDS = ((time(10), time(10, 30), time(11), time(11, 30)),
                  (time(13, 30), time(14), time(14, 30), time(15)))
MINUTE_RUNS = ((time(9, 31), time(11, 32)), (time(13, 1), time(15, 2)))
CONTINUOUS_ROUNDS = 240


def period_slots(batches, hourly_limit, daily_limit):
    if batches == 0:
        return ()
    rounds = min(8, 4 * (hourly_limit // batches))
    if daily_limit is not None:
        rounds = min(rounds, daily_limit // batches)
    counts = (rounds // 2, (rounds + 1) // 2)
    return tuple(ends[(i + 1) * len(ends) // count - 1]
                 for ends, count in zip(HALF_HOUR_ENDS, counts) for i in range(count))


def confirmed_days(calendar, start):
    end = start + timedelta(days=30)
    while start <= end:
        last = min(end, date(start.year, 12, 31))
        cached = calendar(start, last)
        if cached is None:
            # Today's confirmed windows remain usable when later dates are unavailable.
            known_day = calendar(start, start)
            if known_day and start in known_day[0]:
                yield start
            return
        yield from sorted({day for day in cached[0] if start <= day <= last})
        start = last + timedelta(days=1)


def next_slot(earliest, slots, last_end, calendar, *, continuous=False):
    for day in confirmed_days(calendar, earliest.astimezone(SH).date()):
        if continuous:
            for begin, end in MINUTE_RUNS:
                start = datetime.combine(day, begin, tzinfo=SH).astimezone(timezone.utc)
                stop = datetime.combine(day, end, tzinfo=SH).astimezone(timezone.utc)
                if earliest < stop:
                    return None, max(start, earliest)
            continue
        for clock in slots:
            end = datetime.combine(day, clock, tzinfo=SH).astimezone(timezone.utc)
            if last_end is not None and end <= last_end:
                continue
            # Give the provider a minute to publish; the entire next minute is available to cron.
            start = end + timedelta(minutes=1)
            if earliest < start + timedelta(minutes=1):
                return end, max(start, earliest)
    return None, None

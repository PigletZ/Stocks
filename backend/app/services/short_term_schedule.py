"""Trading-session slots for the quota-limited 30-minute monitor."""
from datetime import datetime, time, timedelta, timezone


SH = timezone(timedelta(hours=8))
HALF_HOUR_ENDS = ((time(10), time(10, 30), time(11), time(11, 30)),
                  (time(13, 30), time(14), time(14, 30), time(15)))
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


def next_slot(earliest, slots, last_end):
    local_day = earliest.astimezone(SH).date()
    for offset in range(7):
        day = local_day + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        for clock in slots:
            end = datetime.combine(day, clock, tzinfo=SH).astimezone(timezone.utc)
            if last_end is not None and end <= last_end:
                continue
            # Give the provider a minute to publish; the entire next minute is available to cron.
            start = end + timedelta(minutes=1)
            if earliest < start + timedelta(minutes=1):
                return end, max(start, earliest)
    return None, earliest

"""Regular US equity openings. Same exchange holidays as the technical study."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
CLOSED = frozenset("""
2026-01-01 2026-01-19 2026-02-16 2026-04-03 2026-05-25 2026-06-19 2026-07-03 2026-09-07 2026-11-26 2026-12-25
2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31 2027-06-18 2027-07-05 2027-09-06 2027-11-25 2027-12-24
2028-01-17 2028-02-21 2028-04-14 2028-05-29 2028-06-19 2028-07-04 2028-09-04 2028-11-23 2028-12-25
""".split())


def stamp(value):
    dt = datetime.fromisoformat(value)
    if not dt.tzinfo:
        raise ValueError("Missing timestamp offset")
    return dt.astimezone(NY)


def session(day):
    if not 2026 <= day.year <= 2028:
        raise ValueError("Extend the reviewed exchange calendar before the next 016 session")
    return day.weekday() < 5 and str(day) not in CLOSED


def shift(day, steps):
    d = date.fromisoformat(day)
    stride = 1 if steps >= 0 else -1
    while steps:
        d += timedelta(days=stride)
        if session(d):
            steps -= stride
    return str(d)


def window(day):
    d = date.fromisoformat(day)
    if not session(d):
        raise ValueError("Not a trading session")
    return datetime.combine(d, time(8), NY), datetime.combine(d, time(9, 30), NY)


def between(start, finish):
    """Sessions strictly after start and strictly before finish."""
    while (start := shift(start, 1)) < finish:
        yield start

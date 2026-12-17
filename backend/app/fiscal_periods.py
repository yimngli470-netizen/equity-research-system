"""Calendar checks for filed quarters, separate from approximate projection dates."""
from datetime import date
import re


def long_fourths(history):
    """Accept a 16/17-week Q4 only inside an observed 12/12/12/16(17) pattern.

    A rolling year can start in any quarter. Require four successive fiscal
    labels and three exact intervals, including the Q3 to Q4 transition.
    """
    valid = set()
    for i in range(len(history) - 3):
        window = history[i:i+4]
        numbers = []
        for label, end in window:
            match = re.fullmatch(r"Q([1-4]) FY(\d{4})", str(label or ""))
            if not match or not isinstance(end, date):
                break
            numbers.append(4 * int(match[2]) + int(match[1]) - 1)
        if len(numbers) != 4 or numbers != list(range(numbers[0], numbers[0] + 4)):
            continue
        long_end = None
        for n, (_, prev), (_, end) in zip(numbers[1:], window, window[1:]):
            days = (end - prev).days
            if n % 4 == 3 and days in (112, 119):
                long_end = end
            elif days != 84 or n % 4 == 3:
                break
        else:
            if long_end:
                valid.add(long_end)
    return valid


def consecutive(rows):
    """Newest first. A long fiscal Q4 does not relax the gap limit elsewhere."""
    history = [(getattr(r, "period", None), r.period_end_date) for r in reversed(rows)]
    allowed = long_fourths(history)
    return all(75 <= (end - prev).days <= 100 or (end in allowed and (end - prev).days in (112, 119))
               for (_, prev), (_, end) in zip(history, history[1:]))

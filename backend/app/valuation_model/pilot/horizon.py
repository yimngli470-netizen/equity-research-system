"""Revalue a fixed-share path with retained cash and dated financing claims."""
from .extension import day, number
from .value import _value


def roll_flows(cash, reserve, anchor, flows, terminal, terminal_date, shares, rate, as_of):
    """Return remaining intrinsic value, including cash retained through as_of.

    The opening cash includes the reserve. Flows are (start, end, amount, rate).
    Operating periods (start, end] accrue uniformly. A missing start denotes a
    signed payment on end, possibly after the operating forecast ends. All
    payments already include financing, so do not deduct face debt again.
    """
    anchor, as_of, terminal_date = map(day, (anchor, as_of, terminal_date))
    cash, reserve, rate, terminal = map(number, (cash, reserve, rate, terminal))
    if not anchor <= as_of <= terminal_date:
        raise ValueError("Horizon outside the explicit operating forecast")
    if not cash >= reserve >= 0 or rate < 0:
        raise ValueError("Check opening cash, reserve and discount rate")

    schedule = []
    for start, end, amount, contractual_rate in flows:
        start = day(start) if start is not None else None
        end, amount = day(end), number(amount)
        applied = number(contractual_rate) if contractual_rate is not None else None
        if end <= anchor or (applied is not None and applied < 0):
            raise ValueError("Check payment date and discount rate")
        schedule.append((start, end, amount, applied))

    schedule.sort(key=lambda item: item[1])
    previous = anchor
    for start, end, amount, _ in schedule:
        if start is not None:
            if start != previous or end <= start:
                raise ValueError("Need contiguous operating periods")
            previous = end
        if end <= as_of:
            cash += amount
        elif start is not None and start < as_of:
            cash += amount * (as_of - start).days / (end - start).days
    if previous != terminal_date:
        raise ValueError("Last operating period must end at the terminal date")

    result = _value(schedule, terminal, terminal_date, as_of=as_of, shares=shares,
                    surplus=cash-reserve, debt=0, rate=rate)
    return dict(result, cash=cash,
                operating_pv=result["pv_explicit"]-result["pv_dated"]+result["pv_terminal"],
                net_claims=result["surplus"]+result["pv_dated"])

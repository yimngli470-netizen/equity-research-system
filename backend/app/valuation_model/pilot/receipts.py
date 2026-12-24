"""Private, atomic, content-addressed pilot artifacts. Never write to production tables."""
from calendar import monthrange
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import tempfile
from zoneinfo import ZoneInfo

from app.accountability.contracts import canonical, digest
from app.forecast.model import _add_months

VERSION = "pilot-receipt-1"
NY = ZoneInfo("America/New_York")
_METRICS = ("revenue", "operating_income", "owner_cash_proxy")


def _path(directory, key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("Invalid receipt identifier")
    root = Path(directory).resolve()
    if any((p / ".git").exists() for p in (root, *root.parents)):
        raise ValueError("Keep private research receipts outside Git")
    return root / f"{key}.json"


def _load(directory, key):
    file = _path(directory, key)
    if file.is_symlink():
        raise ValueError("Invalid receipt path")
    row = json.loads(file.read_text(encoding="utf-8"))
    checksum = row.pop("checksum", None)
    if (checksum != digest(row) or row.get("version") != VERSION
            or digest({k: row.get(k) for k in ("version", "kind", "payload")}) != key):
        raise ValueError("Receipt does not match its original content")
    return row


def read(directory, receipt_id, *, kind=None):
    row = _load(directory, receipt_id)
    if kind is not None and row["kind"] != kind:
        raise ValueError("Unexpected receipt kind")
    return row["payload"]


def metadata(directory, receipt_id):
    row = _load(directory, receipt_id)
    return dict(id=receipt_id, **{k: row[k] for k in ("version", "kind", "sealed_at")})


def seal(directory, kind: str, payload: dict) -> str:
    """First writer wins even across processes. Never expose a partially written receipt."""
    if not isinstance(kind, str) or not kind.strip() or not isinstance(payload, dict):
        raise ValueError("Expected a named JSON object")
    row = {"version": VERSION, "kind": kind, "payload": payload}
    key = digest(row)
    dest = _path(directory, key)
    dest.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    row["sealed_at"] = datetime.now(timezone.utc).isoformat()
    row["checksum"] = digest(row)
    with tempfile.NamedTemporaryFile(dir=dest.parent, mode="w", encoding="utf-8") as tmp:
        tmp.write(canonical(row))
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, dest)
        except FileExistsError:
            _load(directory, key)  # Corruption must not trigger a silent replacement.
    return key


def rules() -> dict:
    """Freeze measurement definitions before any pilot observation is known."""
    return {
        "version": "pilot-score-1", "case": "base", "quarter_numbers": [1, 4, 8, 12],
        "cohort": "First eligible seal by ticker, metric, fiscal end, horizon and version."
                  " Separate revisions, reconstructed cases, missing and withheld counts.",
        "operations": {
            "units": "USD per fiscal quarter",
            "revenue": "GAAP consolidated revenue",
            "operating_income": "GAAP consolidated operating income",
            "owner_cash_proxy": "CFO less gross cash capex and stock compensation, fixed shares",
            "observation": "First issuer release with the same definition after registration."
                           " Await missing components. Never substitute restatements.",
            "benchmarks": ["same quarter prior year, if known", "frozen House on matching basis"],
            "errors": ["forecast minus actual", "absolute error", "signed error / positive reported sales"],
        },
        "market": {"horizon_months": 12, "basis": "Nominal comparable security first close"
                   " on or after due date within 7 calendar days. Never score a DCF as a price call.",
                   "benchmarks": ["unchanged quote", "constant multiple where valid", "frozen House"],
                   "errors": ["signed error", "absolute percentage error", "direction"]},
        "investment": {"horizon_months": [12, 36], "benchmark": "SPY",
                       "basis": "Total return from first session close strictly after publication,"
                                " reinvested distributions, matched dates and verified entitlements."},
    }


def _amount(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Expected an explicit USD amount") from None
    if not number.is_finite():
        raise ValueError("Expected a finite USD amount")
    return str(number)


def register(directory, *, baseline_id, calculation_id, quarters=None, ticker="NOW"):
    """Prospective operating metrics only. Historical market comparisons stay diagnostic.

    Registration never adopts a historical cutoff as the time of publication.
    A repeated call with the same calculation reuses its first registration.
    """
    from .issuers.now import VERSION as NOW_VERSION, operating_packet

    baseline = read(directory, baseline_id, kind="baseline")
    calculation = read(directory, calculation_id, kind="calculation")
    if (ticker != "NOW" or calculation.get("baseline_id") != baseline_id
            or calculation.get("ticker") != ticker or calculation.get("version") != NOW_VERSION
            or calculation.get("status") != "research_only" or calculation.get("mode") != "reconstructed"
            or baseline.get("mode") != "reconstructed" or baseline.get("rules") != rules()
            or not baseline.get("as_of") or calculation.get("as_of") != baseline["as_of"]):
        raise ValueError("Registration requires a matching baseline, calculation and policy")

    # Capture verified the forecast digest. Match the exact filtered packet used
    # for pricing, then take targets from pilot outputs, never House projections.
    try:
        issuer = baseline["issuers"][ticker]
        packet = operating_packet(issuer["forecast"])
        calculated = calculation["cases"]["base"]["quarters"]
        rows = [{k: row[k] for k in ("end", *_METRICS)} for row in calculated]
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Incomplete NOW forecast or calculated base quarters") from exc
    if (type(calculation.get("forecast_id")) is not int or calculation["forecast_id"] != packet["id"]
            or calculation.get("packet") != packet):
        raise ValueError("Calculation must match the sealed forecast identity and content")
    if (len(rows) != 12 or calculation.get("registration_quarters") != rows
            or (quarters is not None and quarters != rows)):
        raise ValueError("Register the twelve original base quarters")
    cutoff = datetime.fromisoformat(baseline["cutoff"])
    now = datetime.now(timezone.utc)
    if cutoff.utcoffset() is None or cutoff > datetime.fromisoformat(metadata(directory, baseline_id)["sealed_at"]):
        raise ValueError("Registration requires an observed cutoff")
    base = packet["projections"]["base"]["quarters"]
    if len(base) != 12:
        raise ValueError("Missing quarterly House comparison")
    history = {r["period_end_date"]: r for r in issuer["financials"]}
    if not history:
        raise ValueError("Need a reported fiscal anchor")
    anchor = date.fromisoformat(max(history))
    targets = []
    for index, (row, house) in enumerate(zip(rows, base), 1):
        month = _add_months(anchor, 3 * index)
        expected = month.replace(day=monthrange(month.year, month.month)[1])
        if (not isinstance(row, dict) or row.get("end") != str(expected)
                or house["end_approx"][:7] != str(expected)[:7]):
            raise ValueError("Register consecutive calendar quarters on the NOW fiscal basis")
        values = {k: _amount(row.get(k)) for k in _METRICS}
        if index not in baseline["rules"]["quarter_numbers"]:
            continue
        last = history.get(str(_add_months(expected, -12)), {})
        seasonal = {k: last.get(k) for k in _METRICS[:2]}
        fcf, sbc = last.get("free_cash_flow"), last.get("stock_based_comp")
        seasonal["owner_cash_proxy"] = None if fcf is None or sbc is None else fcf - sbc
        targets.append(dict(status="pending", quarter=index, end=str(expected), forecast=values,
                            house={k: house.get(k) for k in _METRICS[:2]}, prior_year=seasonal))

    registration = dict(mode="prospective", ticker=ticker, role="operating_metrics",
                        baseline_id=baseline_id, calculation_id=calculation_id,
                        rules=baseline["rules"], targets=targets)
    if date.fromisoformat(targets[0]["end"]) <= now.astimezone(NY).date():
        key = digest(dict(version=VERSION, kind="registration", payload=registration))
        if not _path(directory, key).exists():
            raise ValueError("Cannot register a quarter at or after fiscal close")
    return seal(directory, "registration", registration)

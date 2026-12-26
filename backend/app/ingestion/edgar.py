"""SEC EDGAR XBRL ingester — authoritative quarterly financials from filed 10-Q/10-K.

This is the planned source-of-truth for the `financials` table (ANALYST_ROADMAP.md item
0.1/0.2). yfinance gives ~6 shallow quarters; EDGAR `companyfacts` gives the full filed
history with real fiscal-period labels, and every number traces to an SEC filing (the
verifiability spine the long-term analyst needs).

This module extracts and reconciles filed facts, then upserts the authoritative financials
with source provenance. Stale non-EDGAR duplicates are removed by the ingestion entry point.

Real-world XBRL gotchas handled here:
  * Tag evolution — revenue is filed as SalesRevenueNet (pre-2018) then
    RevenueFromContractWithCustomerExcludingAssessedTax (ASC 606). The concept→tag map
    stitches them in priority order.
  * Income statement files discrete 3-month (~90d) contexts → used directly per quarter.
  * Fiscal Q4 is usually only in the annual 10-K (no standalone 10-Q) → derived as
    FY − (Q1+Q2+Q3).
  * Cash-flow statements are cumulative YTD → standalone quarter = YTD(n) − YTD(n-1).
  * Balance-sheet items are point-in-time (instant) → taken by period-end date.
"""

import asyncio
import logging
import math
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from functools import lru_cache

import httpx
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.financial import Financial

logger = logging.getLogger(__name__)

# SEC fair-access policy requires a descriptive User-Agent with contact info.
SEC_UA = "equity-research-system personal-use yimngli470@gmail.com"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

# Canonical concept -> ordered candidate us-gaap tags (first match per period wins).
CONCEPT_TAGS: dict[str, list[str]] = {
    # Customer contracts may exclude other businesses. Prefer the consolidated
    # top line over the component on the same filing.
    "net_revenue": ["RevenuesNetOfInterestExpense"],
    "revenue": [
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "SalesRevenueNet",
    ],
    "cost_of_revenue": ["CostOfGoodsAndServicesSold", "CostOfRevenue"],
    "gross_profit": ["GrossProfit"],  # else derived: revenue - cost_of_revenue
    "operating_income": ["OperatingIncomeLoss"],
    "net_income": ["NetIncomeLoss"],
    # ProfitLoss includes minority earnings: it is NOT an unconditional synonym.
    "consolidated_profit": ["ProfitLoss"],
    "minority_net_income": ["NetIncomeLossAttributableToNoncontrollingInterest"],
    "eps": ["EarningsPerShareDiluted"],
    "operating_cash_flow": [
        "NetCashProvidedByUsedInOperatingActivities",
        "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    ],
    "capex": [
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
        "PaymentsForCapitalImprovements",
    ],
    # balance sheet (instant)
    "total_assets": ["Assets"],
    "total_equity": [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ],
    "cash_and_equivalents": ["CashAndCashEquivalentsAtCarryingValue"],
    # debt components (instant; composed into total_debt — roadmap 4.1)
    "debt_lt_noncurrent": ["LongTermDebtNoncurrent"],
    "debt_lt_current": ["LongTermDebtCurrent"],
    "debt_lt_total": ["LongTermDebt"],  # fallback when the nc/current split isn't filed
    "debt_st_borrowings": ["ShortTermBorrowings", "CommercialPaper"],
    # share counts (roadmap 4.1 — dilution awareness for the forecast model)
    # Issued shares include treasury stock and must never stand in for outstanding shares.
    "shares_outstanding_instant": ["CommonStockSharesOutstanding"],
    "shares_diluted_wavg": ["WeightedAverageNumberOfDilutedSharesOutstanding"],
    # capital-return / dilution flows (cumulative YTD, like cash flow)
    "stock_based_comp": ["ShareBasedCompensation"],
    "buybacks": ["PaymentsForRepurchaseOfCommonStock"],
}

_QTR_ORDER = {"Q1": 1, "Q2": 2, "Q3": 3, "Q4": 4}


@dataclass
class EdgarQuarter:
    """One fiscal quarter assembled from filed XBRL facts."""

    fy: int
    fp: str  # Q1..Q4
    period_end_date: date
    filed_date: date | None = None  # earliest SEC filing reporting this period (M4 gating)
    revenue: float | None = None
    gross_profit: float | None = None
    operating_income: float | None = None
    net_income: float | None = None
    eps: float | None = None
    operating_cash_flow: float | None = None
    free_cash_flow: float | None = None
    total_assets: float | None = None
    total_equity: float | None = None
    cash_and_equivalents: float | None = None
    total_debt: float | None = None
    shares_outstanding: float | None = None
    stock_based_comp: float | None = None
    buybacks: float | None = None
    derived: list[str] = field(default_factory=list)  # which fields were computed, not filed

    @property
    def label(self) -> str:
        return f"{self.fp} FY{self.fy}"


# ── HTTP ──────────────────────────────────────────────────────────────────────

def _get_json(url: str) -> dict:
    with httpx.Client(headers={"User-Agent": SEC_UA}, timeout=30.0) as c:
        r = c.get(url)
        r.raise_for_status()
        return r.json()


@lru_cache(maxsize=1)
def _ticker_map() -> dict[str, int]:
    """{TICKER: cik} from the official SEC map, fetched once per process."""
    data = _get_json(TICKERS_URL)
    return {row["ticker"].upper(): int(row["cik_str"]) for row in data.values()}


def get_cik(ticker: str) -> int | None:
    """Resolve a ticker to its SEC CIK via the official map."""
    return _ticker_map().get(ticker.upper())


def fetch_companyfacts(cik: int) -> dict:
    time.sleep(0.2)  # be polite (SEC asks <=10 req/s)
    return _get_json(FACTS_URL.format(cik=cik))


# ── fact parsing ───────────────────────────────────────────────────────────────

def _dur_days(rec: dict) -> int | None:
    if not rec.get("start") or not rec.get("end"):
        return None
    return (date.fromisoformat(rec["end"]) - date.fromisoformat(rec["start"])).days


def _concept_facts(facts: dict, concept: str, unit: str) -> list[dict]:
    """All facts for a concept across its candidate tags, tagged with priority rank."""
    out: list[dict] = []
    gaap = facts.get("us-gaap", {})
    for rank, tag in enumerate(CONCEPT_TAGS[concept]):
        node = gaap.get(tag)
        if not node:
            continue
        for rec in node.get("units", {}).get(unit, []):
            out.append({**rec, "_rank": rank})
    return out


def _pick(records: list[dict]) -> dict:
    """Among duplicate facts for the same period, prefer the most recently filed
    (handles restatements), then the highest-priority (lowest-rank) tag."""
    return sorted(records, key=lambda r: (r.get("filed", ""), -r["_rank"]))[-1]


def _three_month_map(records: list[dict]) -> dict[tuple[int, str], dict]:
    """{(fy, fp): rec} for discrete ~3-month quarterly facts (Q1-Q3, sometimes Q4)."""
    buckets: dict[tuple[int, str], list[dict]] = {}
    for r in records:
        d = _dur_days(r)
        if d is None or not (80 <= d <= 100):
            continue
        fp, fy = r.get("fp"), r.get("fy")
        if fp not in _QTR_ORDER or fy is None:
            continue
        buckets.setdefault((fy, fp), []).append(r)
    return {k: _pick(v) for k, v in buckets.items()}


def _annual_map(records: list[dict]) -> dict[int, dict]:
    """{fy: rec} for full-year (~365d, fp=FY) facts — used to derive Q4."""
    buckets: dict[int, list[dict]] = {}
    for r in records:
        d = _dur_days(r)
        if d is None or not (350 <= d <= 380) or r.get("fp") != "FY" or r.get("fy") is None:
            continue
        buckets.setdefault(r["fy"], []).append(r)
    return {k: _pick(v) for k, v in buckets.items()}


def _ytd_standalone(records: list[dict], periods: dict) -> dict[tuple[int, str], dict]:
    """Difference cumulative disclosures on the issuer's actual fiscal calendar.

    Duration alone mistakes standalone Q2/Q3 expenses for Q1, and excludes
    24- and 36-week year-to-date amounts. Match both endpoints. Comparative
    columns in a filing can have the same fy/fp as the current period.
    """
    by_span = {}
    for r in records:
        if r.get("start") and r.get("end"):
            by_span.setdefault((r.get("fy"), r["start"], r["end"]), []).append(r)
    out = {}
    for (fy, fp), period in periods.items():
        q = _QTR_ORDER[fp]
        start = periods.get((fy, "Q1"), {}).get("start")
        end = period["end"]
        if not start:
            continue
        matches = by_span.get((fy, start, end))
        if not matches:
            continue
        current = _pick(matches)
        if q == 1:
            out[fy, fp] = current
            continue
        prev_end = periods.get((fy, f"Q{q-1}"), {}).get("end")
        prior = [r for r in by_span.get((fy, start, prev_end), []) if r["_rank"] == current["_rank"]]
        if not prior:
            continue
        days = (date.fromisoformat(end) - date.fromisoformat(prev_end)).days
        if not 80 <= days <= 101 and not (q == 4 and days in (112, 119) and period.get("_derived")):
            continue
        amount = current["val"] - _pick(prior)["val"]
        explicit = by_span.get((fy, period.get("start"), end), [])
        if any(r.get("accn") and r["accn"] == current.get("accn") and
               r["_rank"] == current["_rank"] and r["val"] != amount for r in explicit):
            continue
        out[fy, fp] = {**current, "val": amount}
    return out


def _earliest_filed_map(facts: dict) -> dict[tuple[int, str], date]:
    """{(fy, fp): earliest `filed` date} across the core flow concepts — when the quarter FIRST
    became public. Deliberately the MIN, not `_pick`'s max: `_pick` prefers restated values (filed
    later as comparatives), but availability for point-in-time gating is the original 10-Q/10-K.
    Q4 additionally considers annual (FY) facts, since Q4 is typically derived from the 10-K."""
    out: dict[tuple[int, str], date] = {}

    def _note(key: tuple[int, str], filed_s: str | None) -> None:
        if not filed_s:
            return
        d = date.fromisoformat(filed_s)
        if key not in out or d < out[key]:
            out[key] = d

    for concept, unit in (("net_revenue", "USD"), ("revenue", "USD"), ("operating_income", "USD"),
                          ("net_income", "USD"), ("eps", "USD/shares")):
        for r in _concept_facts(facts, concept, unit):
            dur = _dur_days(r)
            fy, fp = r.get("fy"), r.get("fp")
            if dur is None or fy is None:
                continue
            if 80 <= dur <= 100 and fp in _QTR_ORDER:
                _note((fy, fp), r.get("filed"))
            elif 350 <= dur <= 380 and fp == "FY":
                _note((fy, "Q4"), r.get("filed"))
    return out


def _instant_map(facts: dict, concept: str, unit: str = "USD") -> dict[str, float]:
    """{end_date: val} for point-in-time balance-sheet concepts (latest filed wins)."""
    recs = _concept_facts(facts, concept, unit)
    buckets: dict[str, list[dict]] = {}
    for r in recs:
        if r.get("start"):  # instant facts have no start
            continue
        buckets.setdefault(r["end"], []).append(r)
    return {k: _pick(v)["val"] for k, v in buckets.items()}


def _flow_quarterly(
    facts: dict, concept: str, unit: str = "USD", derive_q4: bool = True
) -> dict[tuple[int, str], dict]:
    """Quarterly map for an income-statement (flow) concept: discrete 90d facts +
    derived Q4 (= FY − Q1 − Q2 − Q3).

    derive_q4 must be False for per-share metrics (EPS): subtracting per-share figures
    across a fiscal year is invalid when a stock split occurred mid-year (it produced
    e.g. NVDA Q4 EPS = -4.49). Derived-Q4 EPS is left absent rather than wrong; it can be
    recomputed later from Q4 net income / diluted shares.
    """
    recs = _concept_facts(facts, concept, unit)
    return _quarterly_from_records(recs, derive_q4=derive_q4)


def _quarterly_from_records(recs: list[dict], *, derive_q4: bool = True) -> dict:
    q = _three_month_map(recs)
    if not derive_q4:
        return q
    annual = _annual_map(recs)
    for fy, arec in annual.items():
        if (fy, "Q4") in q:
            continue
        parts = [q.get((fy, fp)) for fp in ("Q1", "Q2", "Q3")]
        if all(parts):
            # Comparative amounts may carry the filing's fiscal year rather
            # than the year of the observation. Require contiguous periods.
            last = date.fromisoformat(parts[-1]["end"])
            days = (date.fromisoformat(arec["end"]) - last).days
            retail = (days in (112, 119) and parts[0]["start"] == arec["start"]
                      and all(_dur_days(p) == 83 for p in parts))
            if (any((date.fromisoformat(b["start"]) - date.fromisoformat(a["end"])).days != 1
                    for a, b in zip(parts, parts[1:]))
                    or not (80 <= days <= 101 or retail)):
                continue
            value = arec["val"] - sum(p["val"] for p in parts)
            if parts[0]["start"] != arec["start"]:
                # Some filings date annual flows from the preceding balance
                # sheet date. Require a Q4 in that filing or a corroborating
                # annual fact with the exact period. Never import a different
                # amount from a later comparative into this observation.
                if ((date.fromisoformat(parts[0]["start"]) - date.fromisoformat(arec["start"])).days != 1
                        or not arec.get("accn")):
                    continue
                explicit = [r for r in recs if r.get("fy") == fy and r.get("fp") == "FY"
                            and r.get("accn") == arec["accn"] and r["_rank"] == arec["_rank"]
                            and r.get("end") == arec["end"] and r.get("start")
                            and (date.fromisoformat(r["start"]) - last).days == 1]
                if explicit:
                    if all(r["val"] == value for r in explicit):
                        q[(fy, "Q4")] = _pick(explicit)
                    continue
                matches = [r for r in recs if r.get("form") in ("10-K", "10-K/A")
                           and r.get("fp") == "FY" and r.get("accn") and r["accn"] != arec["accn"]
                           and r["_rank"] == arec["_rank"] and r.get("end") == arec["end"]
                           and r.get("start") == parts[0]["start"]]
                if not matches or any(r["val"] != arec["val"] for r in matches):
                    continue
            q[(fy, "Q4")] = {
                "val": value,
                "end": arec["end"],
                "_derived": True,
            }
    return q


def _reconciled_net_income_records(facts: dict) -> list[dict]:
    """Preserve parent NI; fill gaps only with independently reconciled ProfitLoss.

    A missing minority-interest tag is not evidence of zero. Accept either an explicit
    same-filing, same-duration minority deduction, or agreement with diluted EPS times
    diluted weighted shares within half a cent of EPS. Matching accession AND duration
    also prevents mixing annual/quarterly contexts or pre/post-split share bases.
    """
    direct = _concept_facts(facts, "net_income", "USD")
    # A proxy may repeat annual profit with no fiscal labels. It cannot
    # supply a fiscal quarter or suppress a reconcilable annual filing.
    direct_periods, unlabeled = set(), {}
    for r in direct:
        span = (r.get("start"), r.get("end"))
        duration = _dur_days(r)
        if (r.get("fy") is not None and duration is not None
                and ((r.get("fp") == "FY" and 350 <= duration <= 380)
                     or (r.get("fp") in _QTR_ORDER and 80 <= duration <= 100))):
            direct_periods.add(span)
        else:
            unlabeled.setdefault(span, set()).add(r.get("val"))

    def index(concept: str, unit: str) -> dict:
        return {(r.get("start"), r.get("end"), r.get("accn")): r
                for r in _concept_facts(facts, concept, unit) if r.get("accn")}

    eps = index("eps", "USD/shares")
    shares = index("shares_diluted_wavg", "shares")
    minority = index("minority_net_income", "USD")
    result = list(direct)
    for r in _concept_facts(facts, "consolidated_profit", "USD"):
        if (r.get("start"), r.get("end")) in direct_periods or not r.get("accn"):
            continue
        key = (r.get("start"), r.get("end"), r["accn"])
        profit = r.get("val")
        if not isinstance(profit, (int, float)) or not math.isfinite(profit):
            continue
        nci = minority.get(key)
        repeated = unlabeled.get(key[:2], set())
        if nci is not None and math.isfinite(nci["val"]):
            if repeated and repeated != {profit - nci["val"]}:
                continue
            result.append({**r, "val": profit - nci["val"], "_derived": True,
                           "_basis": "ProfitLoss minus explicit minority net income"})
            continue
        ep, sh = eps.get(key), shares.get(key)
        if ep is None or sh is None or not math.isfinite(ep["val"]) or not math.isfinite(sh["val"]) or sh["val"] <= 0:
            continue
        if repeated and repeated != {profit}:
            continue
        if abs(profit / sh["val"] - ep["val"]) <= .005000001:
            result.append({**r, "_derived": True,
                           "_basis": "ProfitLoss reconciled to diluted EPS within $0.005"})
    return result


# ── assembly ─────────────────────────────────────────────────────────────────

def _check_net_revenue(facts, selected):
    """Only cross-foot USD components on the exact same filing and duration."""
    from app.reconciliation.audit import FinancialConflict

    def values(tag):
        result = {}
        for r in facts.get("us-gaap", {}).get(tag, {}).get("units", {}).get("USD", []):
            if r.get("accn") and r.get("start") and r.get("end") and r.get("val") is not None:
                key = (r["accn"], r["start"], r["end"])
                result.setdefault(key, set()).add(r["val"])
        return result

    interest, other = values("InterestIncomeExpenseNet"), values("NoninterestIncome")
    for r in selected.values():
        key = (r.get("accn"), r.get("start"), r.get("end"))
        if len(interest.get(key, ())) == len(other.get(key, ())) == 1:
            expected = next(iter(interest[key])) + next(iter(other[key]))
            if abs(expected - r["val"]) > max(1., .005 * abs(expected)):
                raise FinancialConflict(f"Net revenue {r['val']} conflicts with same-filing interest and "
                                        f"noninterest income totaling {expected} on {key[2]} in {key[0]}.")


def extract_quarters(ticker: str, limit: int | None = None, *, facts: dict | None = None) -> list[EdgarQuarter]:
    """Build the full quarterly financial history for a ticker from EDGAR."""
    cik = get_cik(ticker)
    if cik is None:
        raise ValueError(f"No CIK for ticker {ticker}")
    if facts is None:
        facts = fetch_companyfacts(cik)["facts"]

    # Banks can report fee revenue under the customer-contracts tag. Use
    # filed total net revenue on its own basis for the entire fiscal year.
    # Never infer Q4 by subtracting fees from a full-year consolidated total.
    net_recs = _concept_facts(facts, "net_revenue", "USD")
    bank_years = {r["fy"] for r in net_recs if r.get("fy") is not None and _dur_days(r) is not None}
    rev = {key: rec for key, rec in _flow_quarterly(facts, "revenue").items() if key[0] not in bank_years}
    consolidated = _quarterly_from_records(net_recs)
    if consolidated:
        _check_net_revenue(facts, consolidated)
    rev.update(consolidated)
    cor = _flow_quarterly(facts, "cost_of_revenue")
    gp = _flow_quarterly(facts, "gross_profit")
    oi = _flow_quarterly(facts, "operating_income")
    ni = _quarterly_from_records(_reconciled_net_income_records(facts))
    eps = _flow_quarterly(facts, "eps", unit="USD/shares", derive_q4=False)
    periods = {**eps, **oi, **ni, **rev}
    ocf = _ytd_standalone(_concept_facts(facts, "operating_cash_flow", "USD"), periods)
    capex = _ytd_standalone(_concept_facts(facts, "capex", "USD"), periods)
    assets = _instant_map(facts, "total_assets")
    equity = _instant_map(facts, "total_equity")
    cash = _instant_map(facts, "cash_and_equivalents")
    # 4.1: debt components, share counts, capital-return flows
    debt_ltnc = _instant_map(facts, "debt_lt_noncurrent")
    debt_ltc = _instant_map(facts, "debt_lt_current")
    debt_lt_total = _instant_map(facts, "debt_lt_total")
    debt_st = _instant_map(facts, "debt_st_borrowings")
    shares_inst = _instant_map(facts, "shares_outstanding_instant", unit="shares")
    # Annual diluted share means cannot recover Q4, even with day weights: option
    # dilution and anti-dilutive exclusions are determined separately for each period.
    shares_wavg = _flow_quarterly(facts, "shares_diluted_wavg", unit="shares", derive_q4=False)
    sbc = _ytd_standalone(_concept_facts(facts, "stock_based_comp", "USD"), periods)
    buybacks = _ytd_standalone(_concept_facts(facts, "buybacks", "USD"), periods)

    keys = set(rev) | set(ni) | set(eps) | set(oi)
    filed_map = _earliest_filed_map(facts)
    quarters: list[EdgarQuarter] = []
    for (fy, fp) in keys:
        end_s = (rev.get((fy, fp)) or ni.get((fy, fp)) or eps.get((fy, fp)) or oi.get((fy, fp)))["end"]
        end = date.fromisoformat(end_s)
        eq = EdgarQuarter(fy=fy, fp=fp, period_end_date=end)
        filed = filed_map.get((fy, fp))
        # sanity: a filing can't precede the period it reports; bad metadata → leave None (75d fallback)
        eq.filed_date = filed if filed is not None and filed >= end else None

        def take(m, attr, name):
            r = m.get((fy, fp))
            if r is not None:
                setattr(eq, attr, r["val"])
                if r.get("_derived"):
                    eq.derived.append(name)

        take(rev, "revenue", "revenue")
        take(oi, "operating_income", "operating_income")
        take(ni, "net_income", "net_income")
        take(eps, "eps", "eps")
        take(ocf, "operating_cash_flow", "operating_cash_flow")

        # gross profit: filed GrossProfit, else revenue - cost_of_revenue
        gpr = gp.get((fy, fp))
        if gpr is not None:
            eq.gross_profit = gpr["val"]
        elif fy not in bank_years and eq.revenue is not None and (c := cor.get((fy, fp))) is not None:
            eq.gross_profit = eq.revenue - c["val"]
            eq.derived.append("gross_profit")

        # FCF = OCF - capex
        cx = capex.get((fy, fp))
        # Loan origination and funding are operations for lenders. Preserve
        # the reported cash flows but do not create an industrial FCF multiple.
        if fy not in bank_years and eq.operating_cash_flow is not None and cx is not None:
            eq.free_cash_flow = eq.operating_cash_flow - cx["val"]
            eq.derived.append("free_cash_flow")

        eq.total_assets = assets.get(end_s)
        eq.total_equity = equity.get(end_s)
        eq.cash_and_equivalents = cash.get(end_s)

        # total_debt (4.1): prefer the explicit noncurrent + current split; fall back to the
        # LongTermDebt total. Add short-term borrowings/CP when filed. Composed → marked derived.
        ltnc, ltc = debt_ltnc.get(end_s), debt_ltc.get(end_s)
        st = debt_st.get(end_s) or 0.0
        if ltnc is not None:
            eq.total_debt = ltnc + (ltc or 0.0) + st
            eq.derived.append("total_debt")
        elif (lt_tot := debt_lt_total.get(end_s)) is not None:
            eq.total_debt = lt_tot + st
            eq.derived.append("total_debt")

        # Conservative current diluted-share proxy: the greater of the filed quarterly
        # diluted mean and period-end basic outstanding. A period-end issuance must not
        # disappear just because the historical quarter's average is lower. The exact
        # diluted mean, not this proxy, is used in the EPS reconciliation above.
        # CommonStockSharesIssued is excluded because it includes treasury stock.
        wv = shares_wavg.get((fy, fp))
        diluted = wv["val"] if wv and wv.get("end") == end_s else None
        candidates = [v for v in (diluted, shares_inst.get(end_s))
                      if isinstance(v, (int, float)) and math.isfinite(v) and v > 0]
        sh = max(candidates) if candidates else None
        if sh is not None and sh == diluted:
            eq.derived.append("shares_outstanding")
        if sh is None and eq.net_income and eq.eps:
            sh = abs(eq.net_income / eq.eps)
            eq.derived.append("shares_outstanding")
        eq.shares_outstanding = sh

        take(sbc, "stock_based_comp", "stock_based_comp")
        take(buybacks, "buybacks", "buybacks")
        quarters.append(eq)

    # Collapse quarters that resolve to the same period_end_date — early/restated filings
    # (e.g. UBER pre-IPO 2019) can mislabel fy/fp, and the DB key is (ticker, period_end_date).
    # Keep the richest record (most populated core fields, prefer non-derived).
    def _richness(q: EdgarQuarter) -> tuple[int, int]:
        core = (q.revenue, q.operating_income, q.net_income, q.eps, q.free_cash_flow)
        return (sum(v is not None for v in core), -len(q.derived))

    dedup: dict[date, EdgarQuarter] = {}
    for q in quarters:
        cur = dedup.get(q.period_end_date)
        if cur is None or _richness(q) > _richness(cur):
            dedup[q.period_end_date] = q
    quarters = sorted(dedup.values(), key=lambda x: (x.fy, _QTR_ORDER[x.fp]), reverse=True)
    return quarters[:limit] if limit else quarters


# ── ingestion ─────────────────────────────────────────────────────────────────
# NOTE: EDGAR is the source of truth for the income-statement + cash-flow spine, and (4.1,
# 2026-06-11) the balance-sheet completion: total_debt (composed from LT nc/current + ST
# borrowings), shares_outstanding (max of quarterly diluted/basic instant → NI/EPS fallback), SBC and
# buybacks (YTD-differenced flows, like OCF).

# Fields scoring/forecasting depend on — all covered by the EDGAR extraction.
_EDGAR_FIELDS = (
    "revenue", "gross_profit", "operating_income", "net_income", "eps",
    "free_cash_flow", "operating_cash_flow", "total_assets", "total_equity",
    "cash_and_equivalents", "total_debt", "shares_outstanding",
    "stock_based_comp", "buybacks",
)


def capture_day(at: datetime) -> date:
    """Match the business date used by assessment registration, including after UTC midnight."""
    if at.utcoffset() is None:
        raise ValueError("Expected a timezone-aware capture time")
    return at.astimezone(ZoneInfo("America/New_York")).date()


def _fetch_inline(cik, facts, previous, end, today):
    """Read only the SEC's identified primary accession. No redirects or vendor fallback."""
    from app.ingestion.edgar_inline import MAX_BYTES, filing, reconcile
    with httpx.Client(headers={"User-Agent": SEC_UA}, timeout=25, follow_redirects=False) as client:
        submissions = client.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json").raise_for_status().json()
        if int(submissions["cik"]) != cik:
            raise ValueError("Wrong issuer in the SEC submissions response.")
        found = filing(submissions["filings"]["recent"], cik, end, today)
        if not found:
            return None
        filed, url = found
        time.sleep(0.2)
        xml = bytearray()
        with client.stream("GET", url) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes(chunk_size=65536):
                if len(xml) + len(chunk) > MAX_BYTES:
                    raise ValueError("Inline statement exceeds size limit.")
                xml.extend(chunk)
    data = reconcile(bytes(xml), cik, facts, previous, end)
    return EdgarQuarter(period_end_date=end, filed_date=filed, **data), url


async def _next_inline_quarter(db, ticker, cik, facts, previous, today):
    """Attempt a single missing interim when an issuer release proves a reporting gap."""
    if previous.fp not in ("Q1", "Q2") or (today - previous.period_end_date).days < 80:
        return None
    from app.ingestion.earnings_disclosures import earnings_evidence
    try:
        docs = await earnings_evidence(db, ticker, today)
        ends = {date.fromisoformat(d["period_end"]) for d in docs if d.get("kind") == "earnings_release"
                and d.get("period_end") and (d.get("source_url") or "").startswith(
                    f"https://www.sec.gov/Archives/edgar/data/{cik}/")
                and previous.period_end_date < date.fromisoformat(d["period_end"])
                <= date.fromisoformat(d["date"]) <= today}
        if len(ends) != 1:
            return None
        end = ends.pop()
        if not 80 <= (end - previous.period_end_date).days <= 101:
            return None
        return await asyncio.to_thread(_fetch_inline, cik, facts, previous, end, today)
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, ArithmeticError, AttributeError) as exc:
        # Do not prevent verified historical data from refreshing or mark the gap complete.
        logger.warning("[edgar] %s next inline statement unverified (%s)", ticker, type(exc).__name__)
        return None


async def ingest_financials_edgar(db: AsyncSession, ticker: str) -> int:
    """Upsert the full EDGAR quarterly history into `financials` with provenance,
    then remove any stale non-EDGAR (yfinance) rows for the ticker so the ~2-day
    period-end offset doesn't leave duplicates. Returns rows upserted."""
    cik = get_cik(ticker)
    if cik is None:
        raise ValueError(f"No SEC CIK for ticker {ticker}")
    company = await asyncio.to_thread(fetch_companyfacts, cik)
    facts = company["facts"]
    quarters = await asyncio.to_thread(extract_quarters, ticker, facts=facts)
    if not quarters:
        raise ValueError(f"EDGAR returned no quarters for {ticker}")

    url = FACTS_URL.format(cik=cik)
    today = capture_day(datetime.now(timezone.utc))
    rows = [
        {
            "ticker": ticker,
            "period": q.label,
            "period_end_date": q.period_end_date,
            "filed_date": q.filed_date,
            **{f: getattr(q, f) for f in _EDGAR_FIELDS},
            "source": "edgar",
            "source_url": url,
            "as_of": today,
        }
        for q in quarters
    ]

    # Company Facts can lag a joint filer's original 10-Q for months. Bridge
    # only an absent row. Never patch a partial quarter or the raw facts archive.
    extra = None
    if str(company.get("cik", "")).lstrip("0") == str(cik):
        last = max(quarters, key=lambda item: item.period_end_date)
        if last.fp in ("Q1", "Q2") and (today - last.period_end_date).days >= 80:
            existing = await db.scalar(select(Financial.id).where(
                Financial.ticker == ticker, Financial.source == "edgar",
                Financial.period_end_date > last.period_end_date).limit(1))
            if not existing:
                extra = await _next_inline_quarter(db, ticker, cik, facts, last, today)

    stmt = insert(Financial).values(rows)
    update_cols = {c: getattr(stmt.excluded, c) for c in
                   ("period", "filed_date", *_EDGAR_FIELDS, "source", "source_url", "as_of")}
    stmt = stmt.on_conflict_do_update(constraint="uq_fin_ticker_period", set_=update_cols)
    await db.execute(stmt)
    added = 0
    if extra:
        q, filing_url = extra
        single = insert(Financial).values(ticker=ticker, period=q.label, period_end_date=q.period_end_date,
                   filed_date=q.filed_date, source="edgar", source_url=filing_url, as_of=today,
                   **{f: getattr(q, f) for f in _EDGAR_FIELDS})
        # A concurrent ingest wins. Never upsert an alternative interpretation of an existing period.
        result = await db.scalar(single.on_conflict_do_nothing(constraint="uq_fin_ticker_period")
                                 .returning(Financial.id))
        added = int(result is not None)

    # Drop stale rows from the previous source (date offset means they won't have conflicted).
    await db.execute(
        delete(Financial).where(
            Financial.ticker == ticker,
            Financial.source.is_distinct_from("edgar"),
        )
    )
    from app.assessments.decision_actuals import capture_actuals
    await capture_actuals(db, ticker, facts, url)
    await db.commit()
    logger.info("[edgar] upserted %d quarterly financials for %s", len(rows) + added, ticker)
    return len(rows) + added

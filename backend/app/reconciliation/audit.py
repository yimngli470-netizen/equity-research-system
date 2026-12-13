"""Separate contradictions, investigatory screens, missing evidence and existing holds."""
from dataclasses import asdict, dataclass, field
from datetime import date
import math

VERSION = "financial-reconciliation-1"
CASES = ("bear", "base", "bull")


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def iso(value):
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


class FinancialConflict(ValueError):
    """Evidence conflicts cannot be repaired by silently changing data source."""


@dataclass
class Audit:
    findings: list = field(default_factory=list)
    measures: dict = field(default_factory=dict)
    version: str = VERSION

    def add(self, level, code, detail):
        item = dict(level=level, code=code, detail=detail)
        if item not in self.findings:
            self.findings.append(item)

    def compare(self, code, field_name, observed, expected, tolerance, level="block"):
        if not numeric(observed) or not numeric(expected) or not math.isclose(
                observed, expected, abs_tol=tolerance, rel_tol=1e-10):
            self.add(level, code, f"{field_name} records {observed}, expected {expected}.")

    def require_consistent(self):
        errors = [f["detail"] for f in self.findings if f["level"] == "block"]
        if errors:
            raise FinancialConflict("Financial reconciliation failed. " + " ".join(errors[:3]))

    def snapshot(self):
        return asdict(self)


def statements(audit, facts, cutoff):
    """Check stored quarters, never fill historical holes with today's database."""
    rows = facts.get("financials") or []
    company = facts.get("company") or {}
    audit.measures["statement_count"] = len(rows)
    if " ETF" in (company.get("name") or "").upper():
        audit.add("gap", "fund", "Fund holdings and distributions require a fund-specific model.")
        return
    dated = {}
    for row in rows:
        end = iso(row.get("period_end_date"))
        if not end or end in dated or end > cutoff:
            audit.add("block", "period", f"Invalid, duplicate or future fiscal period {end}.")
            continue
        dated[end] = row
        for key in ("as_of", "filed_date"):
            when = iso(row.get(key))
            if when and (when > cutoff or when < end):
                audit.add("block", "vintage", f"{end} has {key} {when} outside the evidence window ending {cutoff}.")
        if row.get("currency") and row["currency"] != "USD":
            audit.add("block", "currency", f"{end} requires a documented conversion from {row['currency']} to USD.")
        if row.get("scale") not in (None, 1, "units"):
            audit.add("block", "scale", f"{end} amounts must be in units before modeling.")
        for key in ("revenue", "shares_outstanding", "net_income", "eps", "operating_income"):
            value = row.get(key)
            if value is not None and (not numeric(value) or (key == "shares_outstanding" and value <= 0)):
                audit.add("block", "invalid_amount", f"{end} has invalid {key}.")
    if not dated:
        audit.add("gap", "no_financials", "The original starting packet has no quarterly statements.")
    else:
        latest = max(dated)
        audit.measures["statement_end"] = str(latest)
        if dated[latest].get("source") != "edgar":
            audit.add("gap", "basis", "Cannot confirm the statement currency and share basis from the saved source.")
        if dated[latest].get("eps") is None:
            audit.add("gap", "no_eps", f"No filed diluted EPS in the saved {latest} row.")
        for end in sorted(dated, reverse=True)[:4]:
            row = dated[end]
            rev, net, eps, shares, gross, fcf, ocf = (row.get(k) for k in (
                "revenue", "net_income", "eps", "shares_outstanding", "gross_profit",
                "free_cash_flow", "operating_cash_flow"))
            if not numeric(rev):
                audit.add("gap", "revenue_missing", f"No revenue for {end}.")
            elif 0 < rev and any(numeric(v) and v > 1.01 * rev for v in (net, gross)):
                audit.add("review", "top_line", f"{end} profit exceeds revenue. Check consolidated versus component revenue and nonoperating gains.")
            if numeric(fcf) and numeric(ocf) and fcf > ocf + max(1, .01 * abs(ocf)):
                audit.add("review", "cash_flow", f"{end} FCF exceeds operating cash flow. Verify capex sign and basis.")
            if all(numeric(v) for v in (eps, shares, net)) and shares > 0:
                # Income may include preferred/non-controlling items. Instant
                # shares can replace a missing diluted count. Never block on this proxy.
                proxy = net / shares
                if abs(proxy - eps) > max(.03, .05 * abs(eps)):
                    audit.add("review", "share_basis", f"{end} net income / shares gives {proxy:.3f} versus EPS {eps:.3f}. Check attributable income and the diluted denominator.")
    for doc in facts.get("issuer_disclosures") or []:
        end = iso(doc.get("period_end"))
        if doc.get("kind") == "earnings_release" and end and (not dated or end > max(dated)):
            audit.add("gap", "release_ahead", f"Issuer reported {end}, ahead of the structured statements.")

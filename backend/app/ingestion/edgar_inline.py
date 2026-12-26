"""Conservative bridge for a missing Q2/Q3 in SEC Company Facts.

Only consider the subsequent original 10-Q, matching the same issuer's dated
earnings release. A joint filer's subsidiary, dimensional facts, amendments,
unreconciled units and other filing formats cannot supply the missing row.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
import re
from xml.etree import ElementTree as ET

X = "{http://www.xbrl.org/2003/instance}"
I = "{http://www.xbrl.org/2013/inlineXBRL}"
MAX_BYTES = 12_000_000
OCF = "NetCashProvidedByUsedInOperatingActivities"
CAPEX = "PaymentsToAcquirePropertyPlantAndEquipment"
DILUTED = "WeightedAverageNumberOfDilutedSharesOutstanding"
EPS = "EarningsPerShareDiluted"
BUYBACK = "PaymentsForRepurchaseOfCommonStock"
SBC = "ShareBasedCompensation"
SHARES = "CommonStockSharesOutstanding"
PROFIT = ("Revenues", "OperatingIncomeLoss", "NetIncomeLoss")
BALANCE = ("CashAndCashEquivalentsAtCarryingValue", "Assets", "LiabilitiesAndStockholdersEquity",
           "StockholdersEquity", "ShortTermBorrowings", "LongTermDebtCurrent", "LongTermDebtNoncurrent")
TAGS = {*PROFIT, *BALANCE, EPS, DILUTED, SHARES, OCF, CAPEX, BUYBACK, SBC}
DEI = {"DocumentType", "DocumentPeriodEndDate", "EntityCentralIndexKey",
       "DocumentFiscalPeriodFocus", "DocumentFiscalYearFocus"}


def _require(condition):
    if not condition:
        raise ValueError("Unmatched issuer, period, unit or amount in inline 10-Q.")


def filing(recent, cik, end, today):
    """Select exactly one original accession. Never construct paths from arbitrary URLs."""
    hits = [i for i, form in enumerate(recent["form"])
            if form in ("10-Q", "10-Q/A") and recent["reportDate"][i] == str(end)]
    if not hits:
        return None
    i = hits[0]
    _require(len(hits) == 1 and recent["form"][i] == "10-Q" and recent["isInlineXBRL"][i] == 1)
    acc, file = recent["accessionNumber"][i], recent["primaryDocument"][i]
    filed = date.fromisoformat(recent["filingDate"][i])
    _require(end < filed <= today and re.fullmatch(r"\d{10}-\d{2}-\d{6}", acc)
             and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,150}\.html?", file))
    return filed, f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{file}"


def _contexts(root, cik, end):
    contexts, ids = {}, set()
    for el in root.iter(X + "context"):
        key = el.attrib["id"]
        _require(key not in ids)
        ids.add(key)
        if el.find(".//" + X + "segment") is not None or el.find(X + "scenario") is not None:
            continue
        entity = el.find(X + "entity/" + X + "identifier")
        if (entity is None or entity.get("scheme") != "http://www.sec.gov/CIK"
                or entity.text != f"{cik:010d}"):
            continue
        period = el.find(X + "period")
        if period.findtext(X + "instant") == str(end):
            contexts[key] = None
        elif period.findtext(X + "endDate") == str(end):
            contexts[key] = date.fromisoformat(period.findtext(X + "startDate"))
    return contexts


def _units(root):
    units = {}
    for unit in root.iter(X + "unit"):
        key = unit.attrib["id"]
        _require(key not in units)
        measure = unit.findtext(X + "measure")
        if measure in ("iso4217:USD", "xbrli:shares") and len(unit) == 1:
            units[key] = measure
        elif (unit.findtext(X+"divide/"+X+"unitNumerator/"+X+"measure") == "iso4217:USD"
              and unit.findtext(X+"divide/"+X+"unitDenominator/"+X+"measure") == "xbrli:shares"):
            units[key] = "per_share"
        else:
            units[key] = None
    return units


def _read(xml, cik, end):
    _require(0 < len(xml) <= MAX_BYTES and b"<!DOCTYPE" not in xml.upper() and b"\0" not in xml)
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError("Unsupported inline statement format.") from exc
    contexts, units = _contexts(root, cik, end), _units(root)
    dei, figures, bounds = {}, {}, {}
    for node in root.iter():
        ref = node.get("contextRef")
        if ref not in contexts:
            continue
        prefix, _, tag = node.get("name", "").partition(":")
        text = " ".join((node.text or "").split())
        if node.tag == I+"nonNumeric" and prefix == "dei" and tag in DEI:
            if tag == "DocumentPeriodEndDate" and text != str(end):
                text = str(datetime.strptime(text, "%B %d, %Y").date())
            _require(dei.setdefault(tag, text) == text)
        if node.tag != I+"nonFraction" or prefix != "us-gaap" or tag not in TAGS:
            continue
        expected = "per_share" if tag == EPS else "xbrli:shares" if tag in (SHARES, DILUTED) else "iso4217:USD"
        _require(units[node.attrib["unitRef"]] == expected and not len(node)
                 and node.get("sign", "") in {"", "-"} and not node.get("continuedAt")
                 and node.get("format", "") in ("", "ixt:num-dot-decimal")
                 and re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", text))
        scale = int(node.get("scale", 0))
        places = int(node.attrib["decimals"])
        _require(scale in (0, 3, 6) and -scale <= places <= 12 and (tag != EPS or places >= 2))
        value = Decimal(text.replace(",", "")).scaleb(scale) * (-1 if node.get("sign") else 1)
        _require(abs(value) < 10**16 and (tag == EPS or value == int(value)))
        key = tag, contexts[ref]
        _require(figures.setdefault(key, value) == value)
        rounding = Decimal(".5").scaleb(-places)
        bounds[key] = min(rounding, bounds.get(key, rounding))
    _require(dei["EntityCentralIndexKey"] == f"{cik:010d}" and dei["DocumentType"] == "10-Q"
             and dei["DocumentPeriodEndDate"] == str(end))
    return dei, figures, bounds


def reconcile(xml, cik, facts, previous, end):
    """Require balance, per-share and discrete-vs-cumulative identities before use."""
    dei, data, bounds = _read(xml, cik, end)
    fy, fp = int(dei["DocumentFiscalYearFocus"]), dei["DocumentFiscalPeriodFocus"]
    prior = previous.period_end_date
    _require(previous.fp in {"Q1", "Q2"} and fy == previous.fy and fp == f"Q{int(previous.fp[-1])+1}"
             and 80 <= (end-prior).days <= 101 and previous.filed_date and previous.filed_date < end)
    start = prior + timedelta(days=1)
    ytd, = {s for tag, s in data if tag == "Revenues" and s and s < start}
    _require(80*int(fp[-1]) <= (end-ytd).days + 1 <= 101*int(fp[-1]))

    def cumulative(tag):
        matches = [r for r in facts["us-gaap"][tag]["units"]["USD"] if
                   r.get("fy") == fy and r.get("fp") == previous.fp and r.get("form") == "10-Q"
                   and r.get("start") == str(ytd) and r.get("end") == str(prior)]
        _require(matches and {r["filed"] for r in matches} == {str(previous.filed_date)})
        amounts = {r["val"] for r in matches}
        _require(len(amounts) == 1)
        return data[tag, ytd] - amounts.pop()

    for tag in PROFIT:
        _require(data[tag, start] == cumulative(tag))
    shares, eps = data[DILUTED, start], data[EPS, start]
    income = data["NetIncomeLoss", start]
    # Bounds allow for rounding of both monetary amounts and the share count.
    tolerance = (bounds["NetIncomeLoss", start] + shares * bounds[EPS, start] +
                 bounds[DILUTED, start] * (eps + bounds[EPS, start]))
    _require(shares > 0 and income > 0 and eps > 0 and abs(income - shares*eps) <= tolerance)
    cash, assets, claims, equity, st, current, long = (data[t, None] for t in BALANCE)
    _require(assets == claims and assets > equity > 0 and min(cash, st, current, long) >= 0)
    operating, capex = cumulative(OCF), cumulative(CAPEX)
    _require(capex >= 0)
    values = dict(revenue=data["Revenues", start], operating_income=data["OperatingIncomeLoss", start],
                  net_income=income, eps=eps, shares_outstanding=max(shares, data[SHARES, None]),
                  operating_cash_flow=operating, free_cash_flow=operating-capex,
                  total_debt=st+current+long, cash_and_equivalents=cash,
                  total_assets=assets, total_equity=equity)
    for tag, field in ((BUYBACK, "buybacks"), (SBC, "stock_based_comp")):
        if (tag, ytd) in data and tag in facts["us-gaap"]:
            amount = cumulative(tag)
            _require(amount >= 0)
            values[field] = amount
    return dict(fy=fy, fp=fp, **{k: float(v) for k, v in values.items()})

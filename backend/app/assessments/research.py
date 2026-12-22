"""The common question and output contract. Each analyst chooses its own investigation."""
from datetime import date
import json
import math
import re
from urllib.parse import urlsplit

from app.llm.astra_host import INDEPENDENT_MODEL
from app.assessments.scenario_math import INSTRUCTION, SCENARIOS

INPUT_POLICY = "public-ticker-v1"
STANCES = ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell", "Insufficient evidence"]
QUESTION = """Make your own investment decision for the US-listed ticker supplied with this assignment.
Identify the security, issuer and listing independently. Use the correct approach for a fund or ADR.
Investigate the latest public financial information and dated market price yourself. Use information
available as of the specified date. Evaluate the investment at that price over three years. You decide which questions to ask, sources to investigate, valuation
method to use and how to weigh the evidence. Use the live public web tools only for searching
and reading public sources. Every tool call must contain a web lookup or await one in progress.
Avoid standalone code, calculations or tool discovery calls. Python computes scenario means.
Verify reporting currency, listing share basis and any USD conversions. Distinguish facts from assumptions and form your own view. Explain the investment
case, what the price implies, key uncertainties and what would change your mind. Cite the actual
public sources you used. Identify any material data-access limits. Write a standalone report for an
investor. In report_markdown include two short standalone lines. Start one with "Key assumption — "
and quantify the business driver with the largest effect on your three-year value. Show how it
affects that value if estimable. Start the other with "What would change my view — " and name a
dated, observable test. State uncertainty if you cannot quantify an assumption.
Give your own rating and, if defensible, your estimated nominal USD per-share price at the
specified three-year horizon (otherwise null). Also give a separate 12-month outlook using this
same investigation. Independently value that date. Do not interpolate the three-year price.
Give a 12-month rating, a nominal USD per-share target if defensible, and one concise sentence
identifying the decisive assumption, observable catalyst or risk and why the horizons may differ.
Keep the three-year report and its scenario arithmetic separate from the one-year field."""
FIELDS = {
    "stance": {"type": "string", "enum": STANCES},
    "report_markdown": {"type": "string"},
    "target_usd": {"type": ["number", "null"]},
    "sources": {"type": "array", "items": {"type": "string"}},
}
MEASURES = {
    "quote_usd": {"type": ["number", "null"]},
    "quote_date": {"type": ["string", "null"]},
    "required_return_pct": {"type": ["number", "null"]},
}
OUTLOOK = {
    "stance": FIELDS["stance"], "target_usd": FIELDS["target_usd"],
    "driver": {"type": "string"},
}
FIELDS_V2 = {**FIELDS, "outlook_12m": {"type": "object", "properties": OUTLOOK,
             "required": list(OUTLOOK), "additionalProperties": False}}
OUTPUT_FIELDS = {**FIELDS_V2, **MEASURES, "scenarios_36m": SCENARIOS}
SCHEMA = {"type": "object", "properties": OUTPUT_FIELDS,
          "required": list(OUTPUT_FIELDS), "additionalProperties": False}


def public_prompt(ticker, day):
    """Only the security and dates vary. Keep this template versioned for historical replay."""
    from app.forecast.model import _add_months
    return {"ticker": ticker, "assignment": QUESTION + " " + INSTRUCTION, "as_of": str(day),
            "target_date": str(_add_months(day, 36)), "outlook_date": str(_add_months(day, 12)),
            "output": "Return one JSON object with stance, report_markdown, target_usd, sources (public URLs), "
                      "quote_usd and quote_date (USD reference used in your analysis and its YYYY-MM-DD date), "
                      "required_return_pct (your own annual hurdle in percentage points if used) and scenarios_36m. "
                      "Top-level stance and target_usd are for target_date (36 months). Include "
                      "outlook_12m as a nested object with stance, target_usd and driver (text) for outlook_date. "
                      "Use null for any inapplicable or unknown measurement. "
                      "Allowed stances: " + ", ".join(STANCES) + "."}


def make_request(run, author, opus_model):
    if author not in ("astra", "opus"):
        raise ValueError("Unknown independent analyst")
    return {"kind": "independent-web-v1", "run_id": run.id, "author": author,
            "model": INDEPENDENT_MODEL if author == "astra" else opus_model, "effort": "high",
            "input_policy": INPUT_POLICY, "schema": SCHEMA, "prompt": public_prompt(run.ticker, run.as_of)}


def matching_inputs(run, request, facts):
    """Earlier reports used the full starting packet. Never upgrade their provenance."""
    if request.get("run_id") != run.id:
        return False
    prompt = request.get("prompt") or {}
    if "input_policy" not in request:
        return (facts.get("independent_inputs") is None and prompt.get("starting_facts") == facts)
    return (request["input_policy"] == INPUT_POLICY and request.get("schema") == SCHEMA
            and prompt == public_prompt(run.ticker, run.as_of))


def _following_report(before, after, stance):
    """Accept one complete original article with one explicit, matching long-term rating."""
    if stance not in STANCES or re.search(r"(?mi)^# |^(?:\*{2})?(?:Rating|Stance)\s*:", before):
        return None
    report = re.sub(r"^---[ \t]*\r?\n\s*", "", after, count=1).strip()
    if not report.startswith("# ") or len(re.findall(r"(?m)^# ", report)) != 1:
        return None
    # Never use a recommendation in a scenario, conditional sentence or short-term outlook.
    sections = re.findall(r"(?im)^## (?:\d+\.\s*)?(?:Rating logic|Investment decision|Three-year rating)"
                          r"\s*\r?\n\s*\*\*([A-Za-z ]+?)\s+at\s+\$[\d,.]+[.!]?\*\*", report)
    ratings = re.findall(r"(?im)^(?:\*\*)?(?:Rating|Stance)\s*:\s*\**"
                         r"(Strong Buy|Strong Sell|Buy|Hold|Sell|Insufficient evidence)\b", report)
    if (len(sections) != 1 or sections[0].casefold() != stance.casefold()
            or any(x.casefold() != stance.casefold() for x in ratings)
            or len(re.findall(r"(?m)^## ", report)) < 2):
        return None
    return report


def _after_notes(raw):
    """Allow one explicit notes preface and one complete JSON answer, never merge fragments."""
    pieces = re.split(r"(?m)^---[ \t]*\r?\n", raw)
    if len(pieces) != 2:
        raise ValueError("Expected one answer following research notes")
    prefix, answer = pieces
    notes = prefix.split("\n", 1)[-1].strip()
    if (not notes or not re.match(r"^## Research notes[ \t]*\r?\n", prefix)
            or re.search(r"(?mi)^#|[{}]|```|\b(?:buy|sell|hold|reduce|stance|fair value|"
                         r"price target|recommendation|verdict|insufficient evidence)\b|"
                         r"(?<!-)\brating\b|\btarget(?:_usd|\s*[:=])", notes)):
        raise ValueError("Ambiguous research preface")

    def unique(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("Duplicate research answer field")
        return fields

    payload = json.loads(answer, object_pairs_hook=unique)
    if not isinstance(payload, dict) or not set(FIELDS) <= set(payload):
        raise ValueError("Expected one complete research report")
    return payload


def decode_answer(raw, *, require_outlook=False):
    appendix = ""
    if isinstance(raw, str):
        raw = raw.strip()
        blocks = list(re.finditer(r"^```(?:json)?[ \t]*\r?\n(.*?)^```[ \t]*\r?$", raw, re.M | re.S))
        if not blocks and raw.startswith("## Research notes"):
            raw = _after_notes(raw)
        elif len(blocks) == 1:
            block = blocks[0]
            parsed = json.loads(block[1])
            appendix = raw[block.end():].strip()
            # Sometimes the provider writes the complete Markdown report first
            # and ends with a JSON summary. Use only its own text. Never build
            # a report out of status updates or infer a missing stance/target.
            if (isinstance(parsed, dict) and "report_markdown" not in parsed
                    and (not appendix or re.match(r"^(?:\*\*|#+\s*)?Sources\b", appendix, re.I))):
                report = raw[:block.start()].strip()
                if (report.startswith("# ") and "\n## " in report
                        and isinstance(parsed.get("stance"), str)
                        and re.search(r"\b(?:Rating|Stance)\s*:\s*\**" + re.escape(parsed["stance"])
                                      + r"(?=[\s*.,|·]|$)", report, re.I)):
                    parsed["report_markdown"] = report
            if isinstance(parsed, dict) and "report_markdown" not in parsed and appendix:
                report = _following_report(raw[:block.start()], appendix, parsed.get("stance"))
                if report:
                    parsed["report_markdown"] = report
            raw = parsed
        else:
            raw = json.loads(raw)
    # The subscription CLI can attach the source list after the fenced JSON
    # or within report_markdown. Never infer citations from ordinary prose.
    if isinstance(raw, dict):
        raw = dict(raw)
    # Legacy requests have no scenario field. Preserve the submitted distribution for audit.
    has_cases = isinstance(raw, dict) and "scenarios_36m" in raw
    distribution = raw.pop("scenarios_36m") if has_cases else None
    fields = FIELDS_V2 if require_outlook or isinstance(raw, dict) and "outlook_12m" in raw else FIELDS
    if (isinstance(raw, dict) and set(raw) - set(MEASURES) == set(fields) - {"sources"}
            and isinstance(raw.get("report_markdown"), str)):
        section = re.compile(r"(?im)^(?:\*\*|#{1,6}\s*)?Sources\b[^\n]*")
        for part in (appendix, raw["report_markdown"]):
            title = section.search(part)
            if title:
                cited = re.split(r"\n#{1,6}\s", part[title.start():], maxsplit=1)[0]
                links = re.findall(r"\[[^\]\n]+\]\((https?://[^\s()]+)\)", cited)
                if links:
                    raw = {**raw, "sources": list(dict.fromkeys(links))}
                    break
    if not isinstance(raw, dict) or set(raw) - set(MEASURES) != set(fields) or raw["stance"] not in STANCES:
        raise ValueError("Missing investment report fields or unknown stance")
    if not isinstance(raw["report_markdown"], str) or not raw["report_markdown"].strip():
        raise ValueError("Empty investment report")
    target = raw["target_usd"]
    if target is not None and (type(target) not in {int, float} or not math.isfinite(target) or target < 0):
        raise ValueError("Invalid three-year target")
    if fields is FIELDS_V2:
        near = raw["outlook_12m"]
        # A null formatting annotation has no investment content. Preserve
        # the original receipt and accept no other extra fields or values.
        if isinstance(near, dict) and "_note" in near and near["_note"] is None:
            near = raw["outlook_12m"] = {k: v for k, v in near.items() if k != "_note"}
        if (not isinstance(near, dict) or set(near) != set(OUTLOOK) or near["stance"] not in STANCES
                or not isinstance(near["driver"], str) or not near["driver"].strip()):
            raise ValueError("Missing or invalid 12-month outlook")
        price = near["target_usd"]
        if price is not None and (type(price) not in (int, float) or not math.isfinite(price) or price < 0):
            raise ValueError("Invalid 12-month target")
    if not isinstance(raw["sources"], list) or not all(isinstance(url, str) and
            urlsplit(url).scheme in {"https", "http"} and urlsplit(url).hostname for url in raw["sources"]):
        raise ValueError("Source list must contain public web URLs")
    # Optional metadata cannot overwrite the original close or invalidate an otherwise
    # complete legacy report. Never infer a reference price from a target or percentage.
    for field in ("quote_usd", "required_return_pct"):
        v = raw.get(field)
        if v is not None and (type(v) not in (float, int) or not math.isfinite(v)
                              or field == "quote_usd" and v <= 0):
            raw.pop(field)
    if raw.get("quote_date") is not None:
        try:
            date.fromisoformat(raw["quote_date"])
        except (TypeError, ValueError):
            raw.pop("quote_date")
    if has_cases:
        raw["scenarios_36m"] = distribution
    return raw

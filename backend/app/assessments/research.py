"""The common question and output contract. Each analyst chooses its own investigation."""
from datetime import date
import json
import math
import re
from urllib.parse import urlsplit

from app.llm.astra_host import INDEPENDENT_MODEL

STANCES = ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell", "Insufficient evidence"]
QUESTION = """Make your own long-term investment decision for this company's stock at today's valuation,
with a three-year horizon. You decide which questions to ask, sources to investigate, valuation
method to use and how to weigh the evidence. You have live public web research. Investigate
current material facts and the reference price as needed. The supplied dated financials are a
starting point. Distinguish facts from assumptions and form your own view. Explain the investment
case, what the price implies, key uncertainties and what would change your mind. Cite the actual
public sources you used. Identify any material data-access limits. Write a standalone report for an
investor. Give your own rating and, if defensible, your estimated nominal USD per-share price at the
specified three-year horizon (otherwise null)."""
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
SCHEMA = {"type": "object", "properties": {**FIELDS, **MEASURES},
          "required": list(FIELDS) + list(MEASURES), "additionalProperties": False}


def make_request(run, author, facts, opus_model):
    day = run.as_of
    try:
        horizon = day.replace(year=day.year + 3)
    except ValueError:  # Leap day.
        horizon = date(day.year + 3, 2, 28)
    return {"kind": "independent-web-v1", "run_id": run.id, "author": author,
            "model": INDEPENDENT_MODEL if author == "astra" else opus_model, "effort": "high",
            "schema": SCHEMA, "prompt": {"assignment": QUESTION, "as_of": str(day),
            "target_date": str(horizon), "starting_facts": facts,
            "output": "Return one JSON object with stance, report_markdown, target_usd, sources (public URLs), "
                      "quote_usd and quote_date (USD reference used in your analysis and its YYYY-MM-DD date), "
                      "and required_return_pct (your own annual hurdle in percentage points if used). "
                      "Use null for any inapplicable or unknown measurement. "
                      "Allowed stances: " + ", ".join(STANCES) + "."}}


def decode_answer(raw):
    appendix = ""
    if isinstance(raw, str):
        raw = raw.strip()
        blocks = list(re.finditer(r"^```(?:json)?[ \t]*\r?\n(.*?)^```[ \t]*\r?$", raw, re.M | re.S))
        if len(blocks) == 1:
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
            raw = parsed
        else:
            raw = json.loads(raw)
    # The subscription CLI can attach the source list after the fenced JSON
    # or within report_markdown. Never infer citations from ordinary prose.
    if (isinstance(raw, dict) and set(raw) - set(MEASURES) == set(FIELDS) - {"sources"}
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
    if not isinstance(raw, dict) or set(raw) - set(MEASURES) != set(FIELDS) or raw["stance"] not in STANCES:
        raise ValueError("Missing investment report fields or unknown stance")
    if not isinstance(raw["report_markdown"], str) or not raw["report_markdown"].strip():
        raise ValueError("Empty investment report")
    target = raw["target_usd"]
    if target is not None and (type(target) not in {int, float} or not math.isfinite(target) or target < 0):
        raise ValueError("Invalid three-year target")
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
    return raw

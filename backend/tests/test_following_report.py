"""Validate source and stance matching for a report following a structured summary."""
import json
import pytest

from app.assessments.research import decode_answer


def test_full_article_after_summary_requires_unambiguous_matching_stance():
    data = dict(stance="Hold", target_usd=None,
        outlook_12m=dict(stance="Sell", target_usd=90., driver="Cyclical near-term margin risk"))
    prefix = "## Complete\n\n---\n" + chr(96)*3+"json\n"+json.dumps(data)+"\n"+chr(96)*3+"\n---\n\n"
    body = ("# Example Corp\n## Business\nOriginal analysis.\n\n## 5. Rating logic\n\n"
            "**Hold at $123.** Assumptions and business context.\n\n"
            "### Sources\n- [Filing](https://issuer.test/report)")
    assert decode_answer(prefix+body, require_outlook=True) == dict(
        data, report_markdown=body, sources=["https://issuer.test/report"])
    for bad in [body.replace("Hold","Sell"), body.replace("Rating logic", "12-month outlook"),
                body.replace("Hold at","Hold if price falls to"), body.split("###")[0], body+"\n# Other report",
                body+"\n**Rating: Buy**", body+body, "Some thoughts. Hold at $123."]:
        with pytest.raises(ValueError):
            decode_answer(prefix+bad, require_outlook=True)

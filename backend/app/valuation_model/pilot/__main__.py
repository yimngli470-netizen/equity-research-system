"""Explicit capture and offline replay for valuation research only."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path

from . import receipts
from .study import run


async def capture(directory, cutoff, supplement):
    from app.database import async_session
    from .capture import capture_baseline

    if cutoff.utcoffset() is None or cutoff > datetime.now(timezone.utc):
        raise ValueError("Specify a past cutoff with UTC offset")
    async with async_session() as session, session.begin():
        b = await capture_baseline(session, cutoff, flex_compensation=supplement)
    return receipts.seal(directory, "baseline", b)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True, help="Private folder outside Git")
    subs = parser.add_subparsers(dest="command", required=True)
    snap = subs.add_parser("capture", help="Read-only five-company inventory")
    snap.add_argument("--cutoff", type=datetime.fromisoformat, required=True)
    snap.add_argument("--flex-compensation", type=Path)
    replay = subs.add_parser("now", help="Reproduce from a sealed local baseline")
    replay.add_argument("baseline_id")
    replay.add_argument("--register", action="store_true", help="Seal prospective operating tests")
    replay.add_argument("--report", action="store_true", help="Write a private Markdown review")
    standalone = subs.add_parser("now-independent", help="File-only NOW forecast and optional archived comparison")
    standalone.add_argument("--baseline", help="Also replay the reviewed December analyst reports and benchmarks")
    standalone.add_argument("--report", action="store_true", help="Write a private Markdown review")
    from .portfolio_fundamental import TICKERS
    multi = subs.add_parser("independent", help="Run the remaining four pilot issuers offline")
    multi.add_argument("--ticker", choices=TICKERS, help="Limit the review to a single company")
    multi.add_argument("--baseline", help="Also compare the seven reviewed December reports")
    multi.add_argument("--report", action="store_true", help="Write a private, self-contained HTML review")
    args = parser.parse_args()
    if args.command == "capture":
        result = {"baseline": asyncio.run(capture(args.directory, args.cutoff, args.flex_compensation))}
    elif args.command == "independent":
        from .portfolio_review import run as dossier
        result = dossier(args.directory, (args.ticker,) if args.ticker else TICKERS, args.baseline, report=args.report)
    elif args.command == "now-independent":
        from .now_comparison import run as independent
        ids, study, _ = independent(args.directory, args.baseline, report=args.report)
        result = dict(ids)
        for k, case in study["cases"].items():
            result[k] = {j: str(round(v["per_share"], 2)) for j, v in case["values"].items()}
    else:
        ids, b, study, comparison = run(args.directory, args.baseline_id, register=args.register)
        result = dict(ids)
        if args.report:
            from .report import write_report
            result["review"] = str(write_report(args.directory, ids, b, study, comparison))
        for k, case in study["cases"].items():
            result[k] = {j: str(round(case["value"][j]["per_share"], 2)) for j in ("today", "month_12")}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

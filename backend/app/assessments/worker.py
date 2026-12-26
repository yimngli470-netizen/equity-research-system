"""Drain explicit assessment runs. A provider's receipt survives API and browser restarts."""
import asyncio
import logging
import fcntl
import subprocess
import sys
from datetime import datetime, timezone
import os
from pathlib import Path

from sqlalchemy import select

from app.assessments.opus import inference_lock
from app.assessments.history import record_report
from app.assessments.research import INPUT_POLICY, decode_answer, make_request
from app.config import settings
from app.database import async_session
from app.llm.astra_host import digest, load, now, publish
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentReport, AssessmentRun
from contextlib import contextmanager


@contextmanager
def exclusive(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "writer.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # A live writer owns this exact delivery. Leave it pending and
            # continue draining other jobs, without declaring a failed attempt.
            yield False
        else:
            yield True


logger = logging.getLogger(__name__)
AUTHORS = ("opus", "astra")


def queue_root():
    value = os.environ.get("ALPHABET_ASTRA_QUEUE")
    return Path(value) if value else None


def frozen_request(directory, proposed):
    path = directory / "request.json"
    if not path.exists():
        publish(path, proposed)
    job = load(path)
    if (job["run_id"], job["author"]) != (proposed["run_id"], proposed["author"]):
        raise ValueError("Research receipt belongs to a different request")
    if proposed.get("input_policy") == INPUT_POLICY and job != proposed:
        raise ValueError("Stored request differs from the isolated assignment. No analyst dispatched.")
    return job


def opus_result(directory, job):
    finished = directory / "outcome.json"
    if finished.exists():
        return load(finished)
    # Use container-local Linux locks. The macOS bind mount stores the durable receipts
    # but its file locks do not survive a handoff from the API process to its child.
    with inference_lock(job["run_id"]) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        if not finished.exists() and (directory / "started.json").exists():
            # We hold the lock so the original child cannot still be writing.
            # Preserve the ambiguous attempt without dispatching another process.
            interrupted = {"job_id": digest(job), "at": now(),
                           "error": "Opus was interrupted after starting. Its outcome is unknown."}
            publish(finished, interrupted)
            return interrupted
        if not finished.exists():
            # Pass the locked open file description through exec. Otherwise a slow
            # Python startup lets every poll launch another waiting interpreter.
            fd = lock.fileno()
            subprocess.Popen([sys.executable, "-m", "app.assessments.opus", str(directory), str(fd)],
                             pass_fds=(fd,), start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return None


def astra_result(root, job):
    if root is None or not (root / "independent-web-v1.enabled").is_file():
        raise RuntimeError("The live-web ChatGPT subscription worker is unavailable on this installation.")
    key = digest(job)
    dest = root / "jobs" / key
    with exclusive(root) as acquired:
        if not acquired:
            return None
        dest.mkdir(parents=True, exist_ok=True)
        if not (dest / "request.json").exists():
            publish(dest / "request.json", job)
        if load(dest / "request.json") != job:
            raise ValueError("Astra request changed")
        if (dest / "response.json").exists() and (dest / "failure.json").exists():
            raise ValueError("Conflicting Astra receipts require review")
        for filename in ("response.json", "failure.json"):
            if (dest / filename).exists():
                receipt = load(dest / filename)
                if receipt["job_id"] != key:
                    raise ValueError("Mismatched Astra response")
                if filename == "failure.json":
                    return receipt
                if receipt["auth"] != "ChatGPT" or receipt["model"] != job["model"] or receipt["run_id"] != job["run_id"]:
                    raise ValueError("Mismatched Astra model, login or run")
                return {"at": receipt["received_at"], "job_id": key, "response": receipt}
        signal = root / "inbox" / (key + ".job")
        if not signal.exists():
            if (dest / "started.json").exists():
                # Host removes the signal only after publishing the result. Check
                # again to avoid a race on the handoff from the host.
                if any((dest / name).exists() for name in ("response.json", "failure.json")):
                    return None
                raise ValueError("Astra was interrupted after starting. Its outcome is unknown.")
            signal.touch()
    return None


def collect(proposed):
    root = queue_root()
    receipts = root / "independent" if root else Path("/app/config/research/independent/receipts")
    directory = receipts / proposed["run_id"] / proposed["author"]
    if proposed.get("attempt", 1) > 1:
        directory /= f"attempt-{proposed['attempt']}"
    with exclusive(directory) as acquired:
        if not acquired:
            return None
        job = frozen_request(directory, proposed)
        try:
            result = opus_result(directory, job) if job["author"] == "opus" else astra_result(root, job)
        except Exception as exc:
            result = {"job_id": digest(job), "at": now(), "error": str(exc)[:700]}
        if result is None:
            return None
        return report_from_response(job, result)


def report_from_response(job, result):
    """Decode one immutable provider receipt without dispatching or polling a job."""
    if result["job_id"] != digest(job):
        raise ValueError("Outcome does not match saved research request")
    evidence = {"request": job, "receipt": result}
    fields = {"model": job["model"], "event_at": datetime.fromisoformat(result["at"]), "evidence": evidence}
    try:
        if "error" in result:
            raise ValueError(result["error"])
        response = result["response"]
        answer = decode_answer(response["answer"], require_outlook="outlook_date" in job["prompt"])
    except (ValueError, TypeError, KeyError) as exc:
        return {**fields, "status": "failed", "verdict": None, "body": {"error": str(exc)[:700]}}
    body = {"report_markdown": answer["report_markdown"], "sources": answer["sources"],
            "web_tool_calls": len(response.get("web_calls", [])), "targets": []}
    if job.get("input_policy") == INPUT_POLICY:
        body["input_policy"] = INPUT_POLICY
    for field in ("quote_usd", "quote_date", "required_return_pct"):
        if field in answer:
            body[field] = answer[field]
    from app.assessments.scenario_math import calculate
    target, calculation = calculate(answer.get("scenarios_36m"), answer["target_usd"])
    if calculation:
        body["scenario_calculation"] = calculation
    if target is not None:
        body["targets"].append({"date": job["prompt"]["target_date"], "usd": target})
    if "outlook_date" in job["prompt"]:
        body["outlook_12m"] = dict(answer["outlook_12m"], date=job["prompt"]["outlook_date"])
    from app.reconciliation.service import analyst_check
    body["reconciliation"] = analyst_check(body, answer["stance"], job["prompt"], fields["event_at"]).snapshot()
    return {**fields, "status": "published", "verdict": answer["stance"], "body": body}


async def collect_and_save(job):
    try:
        report = await asyncio.to_thread(collect, job)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        # A bad receipt or storage failure belongs to this analyst and company.
        # Preserve the diagnostic and allow the next queued company to proceed.
        report = {"model": job["model"], "status": "failed", "verdict": None,
                  "event_at": datetime.now(timezone.utc), "body": {"error": str(exc)[:700]},
                  "evidence": {"request": job, "collection_error": str(exc)[:700]}}
    if report is None:
        return False
    async with async_session.begin() as db:
        await record_report(db, job["run_id"], job["author"], attempt=job.get("attempt", 1), **report)
    return True


async def process_next(author, limit=1):
    async with async_session() as db:
        recorded = select(AssessmentReport.id).where(
            AssessmentReport.run_id == AssessmentRun.id, AssessmentReport.author == author).exists()
        # Filter scope in SQL. No financials, quote or other evidence cross this boundary.
        rows = (await db.execute(select(
            AssessmentRun.id, AssessmentRun.ticker, AssessmentRun.as_of, AssessmentRun.event_at)
            .join(ResearchEvidence, ResearchEvidence.id == AssessmentRun.evidence_id)
            .where(AssessmentRun.origin.in_(("company_pipeline", "batch_pipeline")), ~recorded,
                   ResearchEvidence.payload["coverage_mode"].astext.is_(None))
            .order_by(AssessmentRun.recorded_at, AssessmentRun.id).limit(limit))).all()
        # A worker restart must rebuild the same frozen assignment, even after a model change.
        jobs = [make_request(run, author, settings.claude_model("opus", run.event_at)) for run in rows]
    return any(await asyncio.gather(*(collect_and_save(job) for job in jobs)))


async def drain(author):
    while True:
        try:
            if await process_next(author, limit=2 if author == "opus" else 1):
                continue
        except Exception:
            logger.exception("Could not record pending independent %s assessment", author)
        await asyncio.sleep(4)

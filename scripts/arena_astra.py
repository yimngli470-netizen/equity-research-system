"""Web-only subscription adapter for the current Codex JSON event stream.

Keep a private copy of the worker module for this job. The shared host and the
pinned technical studies continue using their original event contracts.
"""
import hashlib
import importlib.util
import json

import astra_host as host


def inspect_web(raw, calls, wrappers):
    if calls is None:
        raise ValueError("Expected a web-enabled request")
    # Recent builds wrap JS-hosted web searches in tool_call start/end events.
    # These are separate from command_execution, MCP and other child events.
    # Keep the host policy and delegate every inner event to its normal validator.
    normal, active, seen = [], {}, set()
    in_turn = False
    for line in raw.splitlines():
        e = json.loads(line)
        kind, item = e["type"], e.get("item", {})
        if kind == "turn.started":
            in_turn = True
        if kind == "turn.completed":
            in_turn = False
        if item.get("type") != "tool_call":
            normal.append(line)
            continue
        key, tool = item.get("id"), item.get("tool")
        if (not in_turn or not key or set(item) != {"type", "id", "tool"}
                or tool not in {"exec", "wait"}):
            raise ValueError("Unexpected research tool")
        if kind == "item.started" and key not in seen:
            active[key] = tool
            seen.add(key)
        elif kind == "item.completed" and active.pop(key, None) == tool:
            wrappers.append(dict(id=key, tool=tool))
        else:
            raise ValueError("Unmatched tool event")
    if active:
        raise ValueError("Incomplete tool lifecycle")
    result = host.inspect_turn("\n".join(normal), calls)
    if not calls:
        raise ValueError("No completed web research")
    return result


def run_web(folder, key, binary):
    spec = importlib.util.spec_from_file_location("_arena_subscription", host.__file__)
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    path = folder/"jobs"/key
    request = host.load(path/"request.json")
    if request.get("kind") != "independent-web-v1" or request.get("author") != "astra":
        raise ValueError("Unexpected Arena request")
    def inspect(raw, web_calls):
        wrappers = []
        answer, usage = inspect_web(raw, web_calls, wrappers)
        host.publish(path/"web-events.json", dict(job_id=key, wrappers=wrappers,
                     events_sha256=hashlib.sha256(raw.encode()).hexdigest(), searches=len(web_calls)))
        return answer, usage
    worker.inspect_turn = inspect
    worker.run_job(folder, key, binary)

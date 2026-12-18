"""Subscription receipt format used by both Arena managers, including the original launch."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

INDEPENDENT_MODEL = "gpt-6.3-astra"
EFFORT = "high"


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def publish(path, obj):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        try:
            json.dump({"record": obj, "digest": digest(obj)}, f, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
            os.link(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def load(path):
    v = json.loads(path.read_text())
    if digest(v["record"]) != v["digest"]:
        raise ValueError("Damaged Arena receipt")
    return v["record"]

"""Install the on-demand ChatGPT worker for filings and independent research."""
import fcntl
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LABEL = "local.equity-research.alphabet-astra"
support = Path.home() / "Library/Application Support/EquityResearch/Astra"
queue = support / "queue"
inbox = queue / "inbox"
inbox.mkdir(parents=True, exist_ok=True)
binary = shutil.which("codex")
if not binary:
    raise SystemExit("Install and sign in to the host Codex CLI first.")
worker = support / "astra_research_worker.py"
sources = (ROOT / "backend/app/llm/astra_host.py", ROOT / "scripts/arena_astra.py",
           ROOT / "scripts" / worker.name)
agents = Path.home() / "Library/LaunchAgents"
agents.mkdir(parents=True, exist_ok=True)
plist = agents / (LABEL + ".plist")
scope = "gui/" + str(os.getuid())
service = scope + "/" + LABEL
config = {"Label": LABEL, "ProgramArguments": [sys.executable, str(worker), str(queue), binary],
          "QueueDirectories": [str(inbox)], "ThrottleInterval": 3,
          "StandardErrorPath": str(support / "worker-errors.log")}
with tempfile.TemporaryDirectory(dir=support) as tmp:
    for src in sources:
        shutil.copyfile(src, Path(tmp) / src.name)
    # Check imports with the actual launch interpreter before changing the service.
    subprocess.run([sys.executable, "-B", str(Path(tmp) / worker.name), "--help"],
                   stdout=subprocess.DEVNULL, check=True)
    with (queue / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("The Astra worker is busy. Wait for it to finish.")
        if any(inbox.glob("*.job")):
            raise SystemExit("Finish the existing forecast before updating its worker.")
        if subprocess.run(["launchctl", "print", service], capture_output=True).returncode == 0:
            subprocess.run(["launchctl", "bootout", service], check=True)
        for src in sources:
            os.replace(Path(tmp) / src.name, support / src.name)
        with plist.open("wb") as out:
            plistlib.dump(config, out)
        subprocess.run(["launchctl", "bootstrap", scope, str(plist)], check=True)
(queue / "enabled").touch()
(queue / "independent-web-v1.enabled").touch()
print("Installed the on-demand Astra worker.")

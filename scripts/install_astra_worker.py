"""Install or update the local, on-demand ChatGPT subscription worker for Alphabet."""
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LABEL = "local.equity-research.alphabet-astra"
support = Path.home() / "Library/Application Support/EquityResearch/Astra"
queue = support / "queue"
inbox = queue / "inbox"
inbox.mkdir(parents=True, exist_ok=True)
binary = shutil.which("codex")
if not binary:
    raise SystemExit("Install and sign in to the host Codex CLI first.")
worker = support / "astra_host.py"
shutil.copyfile(ROOT / "backend/app/llm/astra_host.py", worker)
agents = Path.home() / "Library/LaunchAgents"
agents.mkdir(parents=True, exist_ok=True)
plist = agents / (LABEL + ".plist")
scope = "gui/" + str(os.getuid())
service = scope + "/" + LABEL
config = {"Label": LABEL, "ProgramArguments": [sys.executable, str(worker), str(queue), binary],
          "QueueDirectories": [str(inbox)], "ThrottleInterval": 3,
          "StandardErrorPath": str(support / "worker-errors.log")}
if subprocess.run(["launchctl", "print", service], capture_output=True).returncode == 0:
    if any(inbox.glob("*.job")):
        raise SystemExit("Finish the existing forecast before updating its worker.")
    subprocess.run(["launchctl", "bootout", service], check=True)
with plist.open("wb") as out:
    plistlib.dump(config, out)
subprocess.run(["launchctl", "bootstrap", scope, str(plist)], check=True)
(queue / "enabled").touch()
(queue / "independent-web-v1.enabled").touch()
print("Installed the on-demand Astra worker.")

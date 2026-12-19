"""Host entry point. No broker, API key, alternate data provider or historical-run option."""
import sys
from pathlib import Path

backend = Path(__file__).resolve().parents[1]/"backend"
sys.path[:0] = [str(backend), str(backend/"app/llm")]

import astra_host
from app.timing.runner import main

if __name__ == "__main__":
    main(astra_host)

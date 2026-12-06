"""Run one analysis cycle and write a static dashboard file (for a quick check).

For the live, always-on dashboard use:  python scripts/serve.py
Run:   python scripts/run_analysis.py [--open] [--offline]
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trader.config import ROOT, load_settings  # noqa: E402
from trader.dashboard.render import render  # noqa: E402
from trader.pipeline import Pipeline  # noqa: E402


def main() -> int:
    p = Pipeline(load_settings(), offline="--offline" in sys.argv)
    try:
        payload = p.run_cycle()
    finally:
        p.close()
    out = ROOT / "data" / "output"
    out.mkdir(parents=True, exist_ok=True)
    (out / "signals_latest.json").write_text(json.dumps(payload, default=str))
    path = render(payload, out / "dashboard.html")
    print(f"Dashboard: {path}")
    if "--open" in sys.argv and sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

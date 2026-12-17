"""Build your own local model, "trader-gemma", with this app's rules, features and lessons built in.

    .venv/bin/python scripts/build_trader_model.py              # from gemma3:4b
    .venv/bin/python scripts/build_trader_model.py llama3.2:3b  # from another installed model

What it does (takes a few seconds, uses no extra disk: Ollama re-uses the base model's weights):
1. Writes the playbook (trader/ai/playbook.py: features, option rules, day rules, lessons, your track record)
   to data/models/Modelfile.trader.
2. Runs `ollama create trader-gemma -f data/models/Modelfile.trader`.
3. To make the dashboard use it, set local_ai.model: trader-gemma in config/settings.yaml (optional:
   the dashboard already adds the same playbook to every question it asks gemma3:4b).
Re-run it after your rules change or every week or so, so the track record stays current.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trader.ai import playbook  # noqa: E402
from trader.ai.local import OLLAMA_BINS  # noqa: E402
from trader.ai.memory import Memory  # noqa: E402
from trader.config import ROOT, load_settings  # noqa: E402


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "gemma3:4b"
    name = "trader-" + base.split(":")[0].replace(".", "")[:12]
    settings = load_settings()
    mem = Memory(ROOT, settings.get("ai_memory") or {})
    mem.build()
    pb = playbook.build(settings, mem)
    mf = playbook.save(ROOT / "data" / "models" / "Modelfile.trader",
                       playbook.modelfile(base, pb, int((settings.get("local_ai") or {}).get("ask_num_ctx", 8192))))
    print(f"1. Playbook written: {mf} ({len(pb)} characters, {mem.stats()['trades']} past trades summarised)")
    import os
    import shutil
    exe = shutil.which("ollama") or next((b for b in OLLAMA_BINS if os.path.exists(b)), "ollama")
    try:
        r = subprocess.run([exe, "create", name, "-f", str(mf)], capture_output=True, text=True, timeout=300)
    except FileNotFoundError:
        print("2. Ollama not found. Install it with ./scripts/install_local_ai.sh, then run this again.")
        return 1
    if r.returncode != 0:
        print("2. ollama create failed:\n" + (r.stderr or r.stdout)[-800:])
        print("   Is Ollama running? Open the Ollama app, then run this again.")
        return 1
    print(f"2. Model created: {name}  (try it: ollama run {name} \"How do you judge if an option is overpriced?\")")
    print(f"3. Optional: set  local_ai.model: {name}  in config/settings.yaml and restart with ./start.sh")
    return 0


if __name__ == "__main__":
    sys.exit(main())

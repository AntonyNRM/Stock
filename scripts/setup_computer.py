"""Sets up the app on a new Mac, Linux or Windows computer. Started by ./setup.sh or setup.bat, safe to run again.

    --no-ai        skip the local AI (Ollama and its models, about 6 GB)
    --no-restore   start with empty data
    --autostart    also start the dashboard at every login
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trader import backup as B  # noqa: E402
from trader.ai.local import find_ollama, start_ollama  # noqa: E402
from trader.config import ROOT, load_credentials, load_settings  # noqa: E402

WIN, MAC = sys.platform == "win32", sys.platform == "darwin"
START = "start.bat" if WIN else "./start.sh"


def run(*cmd: str) -> bool:
    try:
        return subprocess.run(cmd, cwd=ROOT).returncode == 0
    except OSError:
        return False


def keys() -> str:
    env = ROOT / ".env"
    if not env.exists():
        shutil.copyfile(ROOT / ".env.example", env)
        if not WIN:
            env.chmod(0o600)
    missing = load_credentials(env).missing()
    return f"TO DO: open {env} and fill in {', '.join(missing)}" if missing else "OK"


def data() -> str:
    if (ROOT / "data" / "trades" / "trades.json").exists():
        return "OK, this computer already has trade data (left as it is)"
    try:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            m = B.restore(ROOT, B.download(Path(tmp)))
        return f"OK, restored the backup of {m['created']} from {m['computer']}"
    except B.BackupError as e:
        return f"TO DO: not restored. {e}"


def ollama_answers(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/api/version", timeout=3):
            return True
    except OSError:
        return False


def local_ai() -> str:
    cfg = load_settings().get("local_ai") or {}
    url = cfg.get("ollama_url", "http://localhost:11434").rstrip("/")
    if not find_ollama():
        print("Installing Ollama ...")
        if MAC:
            run("brew", "install", "--cask", "ollama")
        elif WIN:
            run("winget", "install", "-e", "--id", "Ollama.Ollama",
                "--accept-package-agreements", "--accept-source-agreements")
            os.environ["PATH"] += os.pathsep + os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama")
        if not find_ollama():
            return "TO DO: install Ollama from https://ollama.com/download, then run this setup again"
    if not ollama_answers(url):
        start_ollama()
        for _ in range(30):
            if ollama_answers(url):
                break
            time.sleep(1)
        else:
            return "TO DO: open Ollama, then run this setup again"
    kind, path = find_ollama()
    exe = shutil.which("ollama") or (f"{path}/Contents/Resources/ollama" if kind == "app" else path)
    for m in (cfg.get("model", "gemma3:4b"), cfg.get("second_model", "llama3.2:3b")):
        if not run(exe, "pull", m):
            return f"TO DO: the download of {m} failed. Run this setup again"
    if not run(sys.executable, "-m", "pip", "install", "-q", "-r", "requirements-local.txt"):
        return "TO DO: PyTorch and the news / forecast models did not install. Run this setup again"
    if not run(sys.executable, "scripts/build_trader_model.py"):
        return "TO DO: your trader model was not built. Run this setup again"
    return "OK, your trader model is built from your rules and restored trades"


def autostart() -> str:
    if MAC:
        ok = run("bash", "scripts/install_autostart.sh")
    elif WIN:
        ok = run("schtasks", "/Create", "/F", "/SC", "ONLOGON", "/TN", "StockDashboard", "/TR", f'"{ROOT / "start.bat"}"')
    else:
        unit = Path.home() / ".config" / "systemd" / "user" / "stock-dashboard.service"
        unit.parent.mkdir(parents=True, exist_ok=True)
        esc = str(ROOT).replace("%", "%%")
        unit.write_text(f"""[Unit]
Description=Stock dashboard

[Service]
WorkingDirectory={esc}
Environment=PYTHONUTF8=1
ExecStart="{esc}/.venv/bin/python" "{esc}/scripts/serve.py"
Restart=on-failure
RestartSec=30

[Install]
WantedBy=default.target
""", encoding="utf-8")
        ok = run("systemctl", "--user", "daemon-reload") and run("systemctl", "--user", "enable", "--now", unit.name)
    return "OK, starts at every login" if ok else "TO DO: auto-start could not be set up"


def main(args: list[str]) -> int:
    unknown = set(args) - {"--no-ai", "--no-restore", "--autostart"}
    if unknown:
        print(__doc__)
        return 2
    result = {"Keys (.env)": keys()}
    result["Trade data"] = "skipped" if "--no-restore" in args else data()
    result["Local AI"] = "skipped" if "--no-ai" in args else local_ai()
    if "--autostart" in args:
        result["Auto-start"] = autostart()
    print("\nSetup result")
    for i, (k, v) in enumerate(result.items(), 1):
        print(f"{i}. {k}: {v}")
    print(f"\nNext: run {START} and open http://localhost:8000")
    print("Angel One accepts API calls only from the IP address registered on your SmartAPI app: update it there if this")
    print("computer uses another internet connection. Run Auto buy on ONE computer only.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

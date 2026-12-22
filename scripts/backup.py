"""Back up or restore trades, news archive, database and AI lessons (the data/ folder).

    ./backup.sh                      back up to the private GitHub repository        (Windows: backup.bat)
    ./backup.sh list                 show the backups on GitHub
    ./backup.sh restore              get the newest one back (stop the dashboard first)
    ./backup.sh restore NAME         get one back by its name in the list, or from a file
    ./backup.sh file FOLDER          write the backup to a folder (USB disk, cloud drive) instead of GitHub

Never included: .env (your keys). The local AI model is not included either: setup builds it again.
"""
from __future__ import annotations

import socket
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trader import backup as B  # noqa: E402
from trader.config import ROOT, load_settings  # noqa: E402


def dashboard_running() -> bool:
    port = int((load_settings().get("server") or {}).get("port", 8000))
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def restore(name: str | None) -> None:
    if dashboard_running():
        raise B.BackupError("The dashboard is running. Stop it first (./stop.sh, or close its window), then restore.")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(name) if name and Path(name).is_file() else B.download(Path(tmp), name)
        m = B.restore(ROOT, archive)
    print(f"Restored {len(m['files'])} files, saved {m['created']} on {m['computer']}.")
    if m["old"]:
        print(f"The files that were here before are in {m['old']}")
    print("Run Auto buy on ONE computer only, or the two sets of trades will differ.")


def main(args: list[str]) -> int:
    cmd, rest = (args[0], args[1:]) if args else ("github", [])
    try:
        if cmd == "github" and not rest:
            print("Backing up (this takes a minute or two) ...")
            print(f"Saved to {B.REPO}: {B.backup_to_github(ROOT)}")
            print("From now on the dashboard also does this once a day.")
        elif cmd == "list" and not rest:
            print("\n".join(B.online()) or "No backups on GitHub yet.")
        elif cmd == "restore" and len(rest) <= 1:
            restore(rest[0] if rest else None)
        elif cmd == "file" and len(rest) == 1:
            print(f"Saved: {B.create(ROOT, Path(rest[0]).expanduser())}")
        else:
            print(__doc__)
            return 2
    except B.BackupError as e:
        print(f"Not done. {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

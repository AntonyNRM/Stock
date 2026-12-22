"""Backup and restore of everything that exists only on this computer (the data/ folder).

The code is in the GitHub repository; the data goes to the same repository as files attached to a release
called "data-backup" (large files do not belong in git itself). Used by scripts/backup.py and, once a day,
by the dashboard.

Safety rules:
- Nothing is uploaded unless GitHub confirms the repository is PRIVATE (checked again before every upload).
- .env is never read into a backup, and an upload stops if a key from .env is found inside the data.
- The database is copied with SQLite's own backup, so the dashboard can keep running.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import tarfile
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

REPO = "AntonyNRM/Stock"
TAG = "data-backup"
KEEP = 14                                   # newest backups kept on GitHub
STATE = ".backup.json"                      # data/.backup.json: when the last upload worked (this computer only)
SKIP_DIRS = {"cache", "output"}             # downloaded or calculated again by the app
SKIP_SUFFIXES = ("-wal", "-shm", "-journal", ".tmp")
SECRET_NAMES = ("ANGEL_API_KEY", "ANGEL_TOTP_SECRET", "ANTHROPIC_API_KEY", "DATABASE_URL")
NAME = re.compile(r"stock-data-(\d{8}-\d{6})-[\w-]+\.tar\.gz")
IST = timezone(timedelta(hours=5, minutes=30))
CHUNK = 1 << 20


class BackupError(Exception):
    pass


# ---- what goes in ---------------------------------------------------------------------------
def files_to_save(data: Path) -> list[Path]:
    out = []
    for p in sorted(data.rglob("*")):
        rel = p.relative_to(data)
        if p.is_symlink() or not p.is_file() or rel.parts[0] in SKIP_DIRS:
            continue
        # dot files are switches and tokens of this computer (.page_token, .no_login_start, ...)
        if any(part.startswith(".") for part in rel.parts) or p.name.endswith(SKIP_SUFFIXES):
            continue
        out.append(p)
    return out


def _secrets(root: Path) -> list[bytes]:
    env = root / ".env"
    if not env.exists():
        return []
    from dotenv import dotenv_values
    vals = dotenv_values(env, encoding="utf-8")
    return [v.strip().encode() for k in SECRET_NAMES if (v := vals.get(k)) and len(v.strip()) >= 6]


def _complete_lines(path: Path) -> int:
    """Size of a .jsonl file up to its last finished line (the dashboard may be writing the next one)."""
    size = path.stat().st_size
    with open(path, "rb") as f:
        end = size
        while end > 0:
            start = max(0, end - CHUNK)
            f.seek(start)
            i = f.read(end - start).rfind(b"\n")
            if i >= 0:
                return start + i + 1
            end = start
    return 0


def _scan(path: Path, size: int, secrets: list[bytes], rel: str) -> str:
    """SHA-256 of the first `size` bytes; stops if a key from .env is in them."""
    h, tail = hashlib.sha256(), b""
    overlap = max((len(s) for s in secrets), default=1) - 1
    with open(path, "rb") as f:
        while size > 0:
            block = f.read(min(CHUNK, size))
            if not block:
                raise BackupError(f"{rel} got shorter while it was being read. Run the backup again.")
            size -= len(block)
            h.update(block)
            joined = tail + block
            if any(s in joined for s in secrets):
                raise BackupError(f"A key from .env was found inside data/{rel}. Nothing was uploaded.")
            tail = joined[-overlap:] if overlap else b""
    return h.hexdigest()


def create(root: Path, folder: Path) -> Path:
    """Write one backup file into `folder` and return its path."""
    data = root / "data"
    files = files_to_save(data)
    if not files:
        raise BackupError(f"There is nothing to back up in {data}.")
    secrets = _secrets(root)
    host = re.sub(r"[^A-Za-z0-9]+", "-", socket.gethostname().split(".")[0]).strip("-") or "computer"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"stock-data-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{host}.tar.gz"
    manifest = {"created": datetime.now(IST).isoformat(timespec="seconds"), "computer": host, "files": {}}
    part = target.with_name(target.name + ".part")
    with tempfile.TemporaryDirectory() as tmp:
        try:
            with tarfile.open(part, "w:gz", compresslevel=6) as tar:
                for i, src in enumerate(files):
                    rel = src.relative_to(data).as_posix()
                    if src.suffix == ".db":
                        src = _copy_db(src, Path(tmp) / f"{i}.db")
                    # a frozen copy: the dashboard may replace or append to the original at any moment
                    elif src.suffix in (".json", ".csv"):
                        src = Path(shutil.copy2(src, Path(tmp) / f"{i}{src.suffix}"))
                    size = _complete_lines(src) if src.suffix == ".jsonl" else src.stat().st_size
                    manifest["files"][rel] = {"size": size, "sha256": _scan(src, size, secrets, rel)}
                    info = tarfile.TarInfo(f"data/{rel}")
                    info.size, info.mtime, info.mode = size, int(src.stat().st_mtime), 0o600
                    with open(src, "rb") as f:
                        tar.addfile(info, f)
                body = json.dumps(manifest, indent=1).encode()
                info = tarfile.TarInfo("manifest.json")
                info.size, info.mtime = len(body), int(time.time())
                tar.addfile(info, io.BytesIO(body))
            os.replace(part, target)
        finally:
            part.unlink(missing_ok=True)
    return target


def _copy_db(src: Path, dst: Path) -> Path:
    with closing(sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True, timeout=30)) as a, \
            closing(sqlite3.connect(dst)) as b:
        a.backup(b)
        b.execute("PRAGMA journal_mode=DELETE")
        if b.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise BackupError(f"The copy of {src.name} did not pass its check.")
    return dst


# ---- restore --------------------------------------------------------------------------------
def restore(root: Path, archive: Path) -> dict:
    """Check the whole backup first, then put it in data/. Files it replaces are kept in a dated folder."""
    data = root / "data"
    with tempfile.TemporaryDirectory(dir=root, prefix=".restore-") as tmp:
        tmp = Path(tmp)
        seen, manifest = {}, None
        try:
            with tarfile.open(archive, "r:gz") as tar:
                for m in tar:
                    if m.name == "manifest.json":
                        manifest = json.loads(tar.extractfile(m).read())
                        continue
                    parts = PurePosixPath(m.name).parts
                    if not m.isfile() or parts[0] != "data" or ".." in parts or "\\" in m.name or ":" in m.name:
                        raise BackupError(f"Unexpected entry in the backup: {m.name}")
                    out = tmp.joinpath(*parts[1:])
                    out.parent.mkdir(parents=True, exist_ok=True)
                    h = hashlib.sha256()
                    with tar.extractfile(m) as src, open(out, "wb") as dst:
                        while block := src.read(CHUNK):
                            h.update(block)
                            dst.write(block)
                    os.utime(out, (m.mtime, m.mtime))
                    seen["/".join(parts[1:])] = h.hexdigest()
        except (tarfile.TarError, EOFError, OSError) as e:
            raise BackupError(f"The backup file cannot be read ({e}). Nothing was changed.") from e
        if not manifest or seen != {k: v["sha256"] for k, v in manifest["files"].items()}:
            raise BackupError("The backup file is damaged or incomplete. Nothing was changed.")
        old = root / f"data-before-restore-{datetime.now():%Y%m%d-%H%M%S}"
        kept = False
        # an old -wal file next to a restored database would corrupt it: move those away too
        side = [f"{rel}{s}" for rel in seen if rel.endswith(".db") for s in ("-wal", "-shm", "-journal")]
        for rel in side + list(seen):
            cur = data / rel
            if cur.exists():
                (old / rel).parent.mkdir(parents=True, exist_ok=True)
                os.replace(cur, old / rel)
                kept = True
        for rel in seen:
            (data / rel).parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp / rel, data / rel)
    return {**manifest, "old": str(old) if kept else None}


# ---- GitHub ---------------------------------------------------------------------------------
def find_gh() -> str | None:
    """GitHub's command line tool. The dashboard's background service has a short PATH, so look in the usual places."""
    places = ("/opt/homebrew/bin/gh", "/usr/local/bin/gh", "/usr/bin/gh", r"C:\Program Files\GitHub CLI\gh.exe")
    return shutil.which("gh") or next((p for p in places if os.path.exists(p)), None)


def gh(*args: str, timeout: int = 120) -> str:
    exe = find_gh()
    if not exe:
        raise BackupError("GitHub's tool 'gh' is not installed. Install it from https://cli.github.com, "
                          "then run: gh auth login")
    try:
        r = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env={**os.environ, "GH_PROMPT_DISABLED": "1"})
    except subprocess.TimeoutExpired as e:
        raise BackupError(f"GitHub did not finish within {timeout} seconds. Check the internet and try again.") from e
    if r.returncode != 0:
        raise BackupError(f"GitHub said: {(r.stderr or r.stdout).strip()[:400]}\n(If you are not signed in: gh auth login)")
    return r.stdout


def require_private(repo: str = REPO) -> None:
    if gh("api", f"repos/{repo}", "--jq", ".private").strip() != "true":
        raise BackupError(f"{repo} is PUBLIC, so nothing was uploaded: your trades would be visible to everyone. "
                          f"Make it private first: https://github.com/{repo}/settings")


def online(repo: str = REPO) -> list[str]:
    """Names of the backups on GitHub, newest first."""
    if TAG not in gh("api", f"repos/{repo}/releases?per_page=100", "--jq", ".[].tag_name").split():
        return []
    names = gh("release", "view", TAG, "--repo", repo, "--json", "assets", "--jq", ".assets[].name").split()
    return sorted((n for n in names if NAME.fullmatch(n)), key=lambda n: NAME.fullmatch(n)[1], reverse=True)


def upload(root: Path, archive: Path, repo: str = REPO) -> None:
    require_private(repo)
    if TAG not in gh("api", f"repos/{repo}/releases?per_page=100", "--jq", ".[].tag_name").split():
        gh("release", "create", TAG, "--repo", repo, "--prerelease", "--title", "Data backup",
           "--notes", "Trades, news archive and lessons, saved by scripts/backup.py. Keep this repository private.")
    gh("release", "upload", TAG, str(archive), "--repo", repo, timeout=1800)
    names = online(repo)
    if archive.name not in names:
        raise BackupError("GitHub does not list the new backup after the upload. Please run it again.")
    state = root / "data" / STATE
    state.write_text(json.dumps({"at": time.time(), "name": archive.name}), encoding="utf-8")
    for n in names[KEEP:]:
        gh("release", "delete-asset", TAG, n, "--repo", repo, "--yes")


def download(folder: Path, name: str | None = None, repo: str = REPO) -> Path:
    names = online(repo)
    if not names:
        raise BackupError(f"There is no data backup in {repo} yet.")
    name = name or names[0]
    if name not in names:
        raise BackupError(f"{name} is not on GitHub. Available: {', '.join(names)}")
    gh("release", "download", TAG, "--repo", repo, "--pattern", name, "--dir", str(folder), "--clobber", timeout=1800)
    return folder / name


def backup_to_github(root: Path, repo: str = REPO) -> str:
    require_private(repo)                            # before the slow part, and again just before the upload
    with tempfile.TemporaryDirectory() as tmp:
        archive = create(root, Path(tmp))
        upload(root, archive, repo)
        return f"{archive.name} ({archive.stat().st_size / 1e6:.0f} MB)"


# ---- once a day, from the dashboard ---------------------------------------------------------
def due(last: float, at: str, now: datetime | None = None) -> bool:
    """True when no backup was made since the latest daily time (IST). Catches up after the computer was off."""
    now = now or datetime.now(IST)
    hh, mm = (int(x) for x in at.split(":"))
    slot = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if slot > now:
        slot -= timedelta(days=1)
    return last < slot.timestamp()


def daily_loop(root: Path, cfg: dict, log=print) -> None:
    """Starts working after the first backup made by hand, so nothing is uploaded before the owner wants it."""
    state = root / "data" / STATE
    while True:
        time.sleep(600)
        try:
            if state.exists() and due(json.loads(state.read_text(encoding="utf-8"))["at"], str(cfg.get("time", "23:50"))):
                log(f"Daily backup saved to GitHub: {backup_to_github(root)}")
        except Exception as e:
            log(f"Daily backup failed: {e}")
            time.sleep(3600)

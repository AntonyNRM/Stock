import json
import sqlite3
import tarfile
from datetime import datetime

import pytest

from trader import backup as B


def make(root):
    d = root / "data"
    for sub in ("trades/decisions", "news_archive", "cache", "output"):
        (d / sub).mkdir(parents=True)
    (d / "trades/trades.json").write_text('{"trades": [1]}')
    (d / "trades/.page_token").write_text("secret-page-token")
    (d / "news_archive/2026-12.jsonl").write_bytes(b'{"a": 1}\n{"b": 2}\n{"half')
    (d / "cache/x.json").write_text("{}")
    con = sqlite3.connect(d / "market.db")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t (x)")
    con.execute("INSERT INTO t VALUES (42)")
    con.commit()
    return con                                   # stays open: the row is still only in the -wal file


def test_round_trip_with_open_database(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    con = make(a)
    f = B.create(a, tmp_path / "out")
    with tarfile.open(f) as t:
        assert set(t.getnames()) == {"data/trades/trades.json", "data/news_archive/2026-12.jsonl", "data/market.db", "manifest.json"}
    con.close()
    b.mkdir()
    m = B.restore(b, f)
    assert m["old"] is None and len(m["files"]) == 3
    assert (b / "data/news_archive/2026-12.jsonl").read_bytes() == b'{"a": 1}\n{"b": 2}\n'
    con = sqlite3.connect(b / "data/market.db")
    assert con.execute("SELECT x FROM t").fetchone() == (42,)
    con.close()
    assert not list(b.glob(".restore-*"))


def test_restore_keeps_replaced_files_and_stale_wal_away(tmp_path):
    con = make(tmp_path / "a")
    f = B.create(tmp_path / "a", tmp_path)
    con.close()
    d = tmp_path / "b" / "data"
    (d / "trades").mkdir(parents=True)
    (d / "trades/trades.json").write_text("old")
    (d / "market.db-wal").write_text("stale")
    (d / "other.json").write_text("mine")
    old = B.restore(tmp_path / "b", f)["old"]
    assert open(f"{old}/trades/trades.json").read() == "old"
    assert not (d / "market.db-wal").exists() and (d / "other.json").read_text() == "mine"


def test_damaged_backup_changes_nothing(tmp_path):
    con = make(tmp_path / "a")
    f = B.create(tmp_path / "a", tmp_path)
    con.close()
    f.write_bytes(f.read_bytes()[:-200])
    (tmp_path / "b").mkdir()
    with pytest.raises(B.BackupError):
        B.restore(tmp_path / "b", f)
    assert not (tmp_path / "b" / "data").exists()


def test_key_inside_data_stops_the_backup(tmp_path):
    con = make(tmp_path)
    (tmp_path / ".env").write_text("ANGEL_API_KEY=abcd1234\n")
    (tmp_path / "data/trades/journal.csv").write_text("x" * (B.CHUNK - 3) + "abcd1234")     # across two reads
    with pytest.raises(B.BackupError, match="journal.csv"):
        B.create(tmp_path, tmp_path / "out")
    con.close()
    assert not list((tmp_path / "out").iterdir())


@pytest.mark.parametrize("answer", ["false\n", "", "null"])
def test_public_repository_gets_nothing(tmp_path, monkeypatch, answer):
    calls = []
    monkeypatch.setattr(B, "gh", lambda *a, **k: calls.append(a) or answer)
    with pytest.raises(B.BackupError, match="PUBLIC"):
        B.upload(tmp_path, tmp_path / "x.tar.gz")
    assert len(calls) == 1


def test_upload_and_prune(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    names = [f"stock-data-202612{d:02d}-120000-mac.tar.gz" for d in range(1, 16)]
    calls = []

    def gh(*a, **k):
        calls.append(a)
        if a[0] == "api":
            return "true" if a[-1] == ".private" else "data-backup"
        return "\n".join(names) if a[1] == "view" else ""
    monkeypatch.setattr(B, "gh", gh)
    B.upload(tmp_path, tmp_path / names[-1])
    assert [c[3] for c in calls if c[1] == "delete-asset"] == names[:1]
    assert json.loads((tmp_path / "data" / B.STATE).read_text())["name"] == names[-1]


def test_due():
    at = lambda *a: datetime(2026, 12, *a, tzinfo=B.IST)
    last = at(21, 23, 55).timestamp()
    assert not B.due(last, "23:50", at(22, 20, 0))
    assert B.due(last, "23:50", at(22, 23, 51))
    assert B.due(last, "23:50", at(23, 9, 0))

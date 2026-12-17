#!/usr/bin/env python3
"""find-source: an already-ingested URL is found however it was written. sources.source_url is
stored as given, so a plain `WHERE source_url = <canonical>` misses every www. or tracking-param
URL. Standalone: python3 test_find_source.py"""
import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA = HERE.parents[2] / "shared" / "schema.sql"


def find(db, url):
    r = subprocess.run([sys.executable, str(HERE / "ingest_validate.py"), "find-source", url,
                        "--db", str(db)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return [m["id"] for m in json.loads(r.stdout)["matches"]]


with tempfile.TemporaryDirectory() as tmp:
    db = Path(tmp) / "lore.db"
    con = sqlite3.connect(db)
    con.execute("PRAGMA trusted_schema=ON")
    con.executescript(SCHEMA.read_text())
    cols = {r[1]: r for r in con.execute("PRAGMA table_info(sources)")}
    fill = {n: "x" for n, r in cols.items() if r[3] and r[4] is None and n != "id"}
    for url in ("https://www.example.org/a/page", "none", None):
        row = {**fill, "source_url": url}
        con.execute(f"INSERT INTO sources ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                    list(row.values()))
    con.commit()
    con.close()
    assert find(db, "https://www.example.org/a/page") == [1]
    assert find(db, "https://example.org/a/page?utm_source=x#top") == [1]
    assert find(db, "https://example.org/a/other") == []
print("all 3 passed")

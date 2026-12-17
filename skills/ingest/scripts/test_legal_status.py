#!/usr/bin/env python3
"""legal_status.py: set validates, check grades. Standalone: python3 test_legal_status.py"""
import json
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA = (HERE.parents[2] / "shared" / "schema.sql").read_text()
n = 0


def ok(name, cond, detail=""):
    global n
    assert cond, f"{name}: {detail}"
    n += 1


def run(db, *args):
    r = subprocess.run([sys.executable, str(HERE / "legal_status.py"), *args, "--db", str(db)],
                       capture_output=True, text=True)
    assert r.returncode in (0, 1), r.stderr
    return r.returncode, json.loads(r.stdout)


def put(db, sid, status, *extra):
    return run(db, "set", "--source-id", str(sid), "--status", status,
               "--evidence", "https://court.example/x", *extra)


def verdicts(db, *args):
    code, out = run(db, "check", *args)
    return code, {x["source_id"]: x["verdict"] for x in out.get("legal_sources", [])}


with tempfile.TemporaryDirectory() as tmp:
    db = Path(tmp) / "lore.db"
    con = sqlite3.connect(db)
    con.execute("PRAGMA trusted_schema=ON")
    con.executescript(SCHEMA)
    con.execute("DROP TABLE legal_status")  # a corpus made before this feature
    for name, url, domain in (("Ruling", "https://news.example/ruling", "legal"),
                              ("Act", "https://www.legislation.gov.uk/ukpga/2018/12", "policy"),
                              ("Cholera", "https://www.who.int/cholera", "health"),
                              ("Local PDF", None, "health")):
        con.execute("INSERT INTO sources (source_name, source_url, domain) VALUES (?,?,?)",
                    (name, url, domain))
    con.commit()
    con.close()

    ok("old corpus: legal sources unchecked, others ignored",
       verdicts(db) == (0, {1: "unchecked", 2: "unchecked"}), verdicts(db))
    ok("active", put(db, 1, "active")[0] == 0)
    ok("current", verdicts(db)[1][1] == "current")
    old = (date.today() - timedelta(days=91)).isoformat()
    put(db, 1, "active", "--checked", old)
    ok("stale after 90 days", verdicts(db)[1][1] == "stale")
    put(db, 1, "pending", "--note", "on appeal")
    ok("pending", verdicts(db) == (0, {1: "pending", 2: "unchecked"}))
    put(db, 1, "overturned", "--note", "reversed 2022", "--checked", old)
    ok("overturned is outdated however old the check", verdicts(db) == (1, {1: "outdated", 2: "unchecked"}))
    ok("filter by id", verdicts(db, "--source-ids", "2,3") == (0, {2: "unchecked"}))
    ok("a saved status makes any source legal",
       put(db, 4, "active")[0] == 0 and verdicts(db)[1].get(4) == "current")
    ok("unknown id fails", run(db, "check", "--source-ids", "99")[0] == 1)
    ok("bad status", put(db, 1, "fine")[0] == 1)
    ok("note needed unless active", put(db, 1, "superseded")[0] == 1)
    ok("future date", put(db, 1, "active", "--checked", "2999-01-01")[0] == 1)
    ok("evidence must be a URL", run(db, "set", "--source-id", "1", "--status", "active",
                                     "--evidence", "I remember")[0] == 1)
    ok("unknown source", put(db, 99, "active")[0] == 1)
print(f"all {n} passed")

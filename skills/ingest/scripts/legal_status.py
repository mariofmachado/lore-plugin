#!/usr/bin/env python3
"""legal_status: is the law behind a source still good?

A statute or ruling keeps its text but can lose its force. `set` records what a live check found;
`check` reports whether the sources a draft relies on are safe to state as current law.

  legal_status.py set --source-id N --status S --evidence URL [--checked YYYY-MM-DD] [--note TEXT]
  legal_status.py check [--source-ids 1,2,3]      # default: every legal source

Statuses: active | pending (on appeal, remanded, proposed, not yet in force) | superseded | overturned
Verdicts: current | pending | unchecked | stale (checked > MAX_AGE_DAYS ago) | outdated
A legal source is one with domain 'legal', a URL capture.py reads as primary law, or a saved status.

DB: --db, else $LORE_DB, else $LORE_HOME/lore.db, else ~/lore/lore.db.
Exit: 0 = ok (read the verdicts) | 1 = a source is outdated, or bad input | 2 = usage/unexpected
"""
import argparse
import json
import os
import sqlite3
import sys
from datetime import date
from pathlib import Path

from capture import detect_legal

STATUSES = ("active", "pending", "superseded", "overturned")
MAX_AGE_DAYS = 90
# Same DDL as shared/schema.sql; created here too so older corpora need no migration.
DDL = """CREATE TABLE IF NOT EXISTS legal_status (
  source_id    INTEGER PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE,
  status       TEXT NOT NULL,
  checked_at   TEXT NOT NULL,
  evidence_url TEXT NOT NULL,
  note         TEXT
)"""


def _emit(payload, code):
    print(json.dumps(payload, ensure_ascii=False))
    sys.exit(code)


def _connect(args):
    home = os.path.expanduser(os.environ.get("LORE_HOME", "~/lore"))
    path = Path(args.db or os.environ.get("LORE_DB") or os.path.join(home, "lore.db"))
    if not path.exists():
        _emit({"ok": False, "reason": f"no corpus at {path}"}, 2)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def cmd_set(args):
    problems = []
    if args.status not in STATUSES:
        problems.append(f"status must be one of {', '.join(STATUSES)}")
    if not args.evidence.startswith(("http://", "https://")):
        problems.append("--evidence must be the URL that shows the status, never memory")
    try:
        if date.fromisoformat(args.checked) > date.today():
            problems.append("--checked is in the future")
    except ValueError:
        problems.append("--checked must be YYYY-MM-DD")
    if args.status != "active" and not (args.note or "").strip():
        problems.append("--note is required unless active: say what replaced, reversed or is pending")
    con = _connect(args)
    if not con.execute("SELECT 1 FROM sources WHERE id = ?", (args.source_id,)).fetchone():
        problems.append(f"no source {args.source_id}")
    if problems:
        _emit({"ok": False, "problems": problems}, 1)
    with con:
        con.execute(DDL)
        con.execute("INSERT OR REPLACE INTO legal_status VALUES (?,?,?,?,?)",
                    (args.source_id, args.status, args.checked, args.evidence, args.note))
    _emit({"ok": True, "source_id": args.source_id, "status": args.status,
           "checked_at": args.checked}, 0)


def _verdict(row):
    if row is None:
        return "unchecked", "no one has recorded whether this is still good law"
    if row["status"] in ("superseded", "overturned"):
        return "outdated", f"{row['status']}: {row['note']}"
    age = (date.today() - date.fromisoformat(row["checked_at"])).days
    if age > MAX_AGE_DAYS:
        return "stale", f"last checked {age} days ago (limit {MAX_AGE_DAYS})"
    if row["status"] == "pending":
        return "pending", row["note"]
    return "current", f"active, checked {row['checked_at']}"


def cmd_check(args):
    con = _connect(args)
    has_table = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'legal_status'").fetchone()
    saved = {r["source_id"]: r for r in con.execute("SELECT * FROM legal_status")} if has_table else {}
    wanted = {int(i) for i in args.source_ids.split(",")} if args.source_ids else None
    out, found = [], set()
    for s in con.execute("SELECT id, source_name, source_url, domain FROM sources ORDER BY id"):
        if wanted is not None and s["id"] not in wanted:
            continue
        found.add(s["id"])
        is_legal = (s["id"] in saved or (s["domain"] or "").lower() == "legal"
                    or detect_legal(s["source_url"] or "", s["source_name"] or "")[0])
        if not is_legal:
            continue
        row = saved.get(s["id"])
        verdict, reason = _verdict(row)
        out.append({"source_id": s["id"], "source_name": s["source_name"], "verdict": verdict,
                    "reason": reason, "evidence_url": row["evidence_url"] if row else None})
    if wanted and wanted - found:
        _emit({"ok": False, "reason": f"no such source: {sorted(wanted - found)}"}, 1)
    outdated = any(x["verdict"] == "outdated" for x in out)
    _emit({"ok": not outdated, "legal_sources": out}, 1 if outdated else 0)


def main():
    p = argparse.ArgumentParser(prog="legal_status")
    sub = p.add_subparsers(required=True)
    s = sub.add_parser("set")
    s.add_argument("--source-id", type=int, required=True)
    s.add_argument("--status", required=True)
    s.add_argument("--evidence", required=True)
    s.add_argument("--checked", default=date.today().isoformat())
    s.add_argument("--note")
    s.set_defaults(func=cmd_set)
    c = sub.add_parser("check")
    c.add_argument("--source-ids")
    c.set_defaults(func=cmd_check)
    for x in (s, c):
        x.add_argument("--db")
    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

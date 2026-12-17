#!/usr/bin/env python3
"""verify_schema_match: prove the migrated live DB's `sources` layout byte-matches a fresh
build from shared/schema.sql. This is the anti-drift invariant the migrations promise (the
date/freshness columns were ALTER-appended last; schema.sql must declare them last too, in the
same order + types) so a future table redefinition behaves identically on a fresh vs migrated DB.

Pure stdlib + sqlite3. Builds a throwaway :memory: DB from schema.sql and compares
`pragma_table_info('sources')` (cid, name, type, notnull, dflt_value, pk) against the live DB.

Exit code:
  0 = match (or live DB intentionally absent on this host -> SKIP, still 0; printed loudly)
  1 = DRIFT (the live layout differs from a fresh schema.sql build) -> investigate before any
      future migration that copies rows
  2 = usage / unexpected error

Usage:
  verify_schema_match.py [path/to/lore.db]   # default: $LORE_DB, else $LORE_HOME/lore.db, else ~/lore/lore.db
"""
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA = HERE.parent.parent.parent / "shared" / "schema.sql"
import os
DEFAULT_LIVE_DB = Path(os.path.expanduser(os.environ.get("LORE_DB") or os.path.join(
    os.environ.get("LORE_HOME", "~/lore"), "lore.db")))


def sources_layout(con):
    """The full physical layout of `sources`: (cid, name, type, notnull, dflt_value, pk)."""
    return [tuple(r) for r in con.execute("PRAGMA table_info(sources)").fetchall()]


def table_layout(con, table):
    """Physical layout of a table: (cid, name, type, notnull, dflt_value, pk)."""
    return [tuple(r) for r in con.execute(f"PRAGMA table_info({table})").fetchall()]


def main():
    live_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_LIVE_DB

    if not SCHEMA.is_file():
        print(f"[ERROR] schema.sql not found at {SCHEMA}")
        return 2

    fresh = sqlite3.connect(":memory:")
    fresh.executescript(SCHEMA.read_text())
    fresh_layout = sources_layout(fresh)
    fresh_stubs = table_layout(fresh, "source_stubs")
    fresh.close()

    if not live_path.exists():
        print(f"[SKIP] live DB not present at {live_path}; "
              f"cannot verify against production on this host.")
        print(f"       fresh schema.sql build has {len(fresh_layout)} columns; "
              f"last = {fresh_layout[-1][1]!r}.")
        return 0

    live = sqlite3.connect(f"file:{live_path}?mode=ro", uri=True)
    live_layout = sources_layout(live)
    live.close()

    if live_layout == fresh_layout:
        live2 = sqlite3.connect(f"file:{live_path}?mode=ro", uri=True)
        live_stubs = table_layout(live2, "source_stubs")
        live2.close()
        if live_stubs != fresh_stubs:
            print("[DRIFT] live `source_stubs` layout differs from a fresh schema.sql build.")
            print(f"  fresh: {[c[1] for c in fresh_stubs]}")
            print(f"  live : {[c[1] for c in live_stubs]}")
            return 1
        print(f"[OK] live DB byte-matches a fresh schema.sql build "
              f"({len(fresh_layout)} sources columns, last = {fresh_layout[-1][1]!r}; "
              f"source_stubs verified, {len(fresh_stubs)} columns).")
        return 0

    print("[DRIFT] live `sources` layout differs from a fresh schema.sql build.")
    fresh_names = [c[1] for c in fresh_layout]
    live_names = [c[1] for c in live_layout]
    print(f"  fresh: {fresh_names}")
    print(f"  live : {live_names}")
    # show the first differing column for a fast diagnosis
    for i in range(max(len(fresh_layout), len(live_layout))):
        f = fresh_layout[i] if i < len(fresh_layout) else None
        l = live_layout[i] if i < len(live_layout) else None
        if f != l:
            print(f"  first divergence at cid {i}: fresh={f} live={l}")
            break
    return 1


if __name__ == "__main__":
    sys.exit(main())

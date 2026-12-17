#!/usr/bin/env python3
"""Phase 4 DB-invariant tests for the freshness_contract column.

Verifies the data-integrity must-fixes from the plan:
  1. freshness_contract exists and is the LAST column of `sources`.
  2. A fresh build from schema.sql byte-matches the migrated live-table column layout.
  3. The enum round-trips (frozen / point_in_time / NULL).
  4. WHITELIST RULE: only 'frozen' is trusted; NULL and point_in_time are not.
  5. The re-ingest teardown UPDATE preserves freshness_contract by omission.

Pure stdlib + sqlite3. No network, no live db mutation (uses :memory: from schema.sql).
"""
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHARED = HERE.parent.parent.parent / "shared"
SCHEMA = SHARED / "schema.sql"

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"{name} [PASS]")
    else:
        failed += 1
        print(f"{name} [FAIL] {detail}")


def fresh_db():
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA.read_text())
    return con


def cols(con):
    return [r[1] for r in con.execute("PRAGMA table_info(sources)").fetchall()]


# 1. column exists. (It is no longer the LAST column: the 2026-06-01 scope/audience migration
#    additively appended client_scope + audience AFTER it, which is the intended pattern — every
#    new additive column lands last. The position invariant that actually matters is check #2:
#    schema.sql's column order must byte-match the live migrated DB. Asserting a fixed "last
#    column" name is the drift trap, so we assert presence here and let #2 guard ordering.)
con = fresh_db()
c = cols(con)
check("freshness_contract exists", "freshness_contract" in c)

# 2. byte-match: the live migrated DB's `sources` column order MUST equal a fresh build from
#    schema.sql. This is the real anti-drift proof (the migration ALTERed the column on last;
#    schema.sql must declare it last too). Skip gracefully if the live DB isn't on this host.
LIVE_DB = HERE.parent.parent.parent.parent / "lore" / "lore.db"
if LIVE_DB.exists():
    live = sqlite3.connect(f"file:{LIVE_DB}?mode=ro", uri=True)
    live_cols = cols(live)
    live.close()
    check("live migrated DB byte-matches fresh schema build", live_cols == c,
          f"live={live_cols}\nfresh={c}")
else:
    print(f"live migrated DB byte-match [SKIP] {LIVE_DB} not present")

# 3. enum round-trip
con.execute("""INSERT INTO sources (id, source_name, parity_file_path, freshness_contract)
               VALUES (1,'frozen src','sources/a.md','frozen'),
                      (2,'pit src','sources/b.md','point_in_time'),
                      (3,'null src','sources/c.md',NULL)""")
got = {r[0]: r[1] for r in con.execute(
    "SELECT id, freshness_contract FROM sources").fetchall()}
check("enum round-trip frozen", got[1] == "frozen")
check("enum round-trip point_in_time", got[2] == "point_in_time")
check("enum round-trip NULL", got[3] is None)

# 4. WHITELIST RULE: only 'frozen' is trusted. The correct predicate is
#    `freshness_contract = 'frozen'`; the FORBIDDEN `!= 'point_in_time'` would wrongly
#    include the NULL row.
trusted = {r[0] for r in con.execute(
    "SELECT id FROM sources WHERE freshness_contract = 'frozen'").fetchall()}
check("whitelist trusts only frozen", trusted == {1})
# 4a. The BARE `!= 'point_in_time'` happens to exclude NULL here (SQLite 3-valued logic:
#     NULL != x is NULL, not true), so it returns {1} only. This is NOT why the predicate is
#     forbidden -- it looks safe in isolation, which is the trap.
bare_neq = {r[0] for r in con.execute(
    "SELECT id FROM sources WHERE freshness_contract != 'point_in_time'").fetchall()}
check("bare != 'point_in_time' excludes NULL (looks safe, masks the real hazard)",
      bare_neq == {1},
      f"bare != returned {bare_neq}")
# 4b. THE REAL DANGER: the moment a naive author NULL-guards the column (COALESCE/IFNULL),
#     the forbidden predicate admits the NULL row as trusted. This is WHY `!= 'point_in_time'`
#     is forbidden and `= 'frozen'` is mandated. Row 3 (NULL) MUST leak in here.
coalesced_neq = {r[0] for r in con.execute(
    "SELECT id FROM sources WHERE COALESCE(freshness_contract,'') != 'point_in_time'").fetchall()}
check("FORBIDDEN COALESCE(...) != 'point_in_time' wrongly trusts NULL (row 3 leaks)",
      coalesced_neq == {1, 3},
      f"COALESCE variant returned {coalesced_neq}; expected the NULL row (3) to leak in")

# 5. teardown UPDATE preserves contract by omission
con.execute("""UPDATE sources SET status='ingested', last_verified=NULL
               WHERE id = 1""")
after = con.execute(
    "SELECT freshness_contract FROM sources WHERE id=1").fetchone()[0]
check("re-ingest teardown preserves contract by omission", after == "frozen")

# 6. LIGHTWEIGHT PATH (2026-06-06 nullable migration). Run LAST so these extra rows never
#    pollute the freshness-predicate fixtures above. A single_draw source writes
#    parity_file_path = NULL + new columns round-trip; a pre-migration schema (NOT NULL) would
#    raise IntegrityError here. A re_mined row still carries a parity path (regression guard).
con.execute("""INSERT INTO sources
                 (id, source_name, parity_file_path, capture_mode, skipped_figures,
                  population, geography, date_published, freshness_contract, status)
               VALUES (10,'single-draw src',NULL,'single_draw',0,
                       'India mobile installs','India','2025-01-01','point_in_time','ingested')""")
ld = con.execute(
    "SELECT parity_file_path, capture_mode, skipped_figures FROM sources WHERE id=10").fetchone()
check("single_draw row accepts parity_file_path = NULL", ld[0] is None)
check("capture_mode round-trips single_draw", ld[1] == "single_draw")
check("skipped_figures round-trips", ld[2] == 0)
con.execute("""INSERT INTO sources (id, source_name, parity_file_path, capture_mode, status)
               VALUES (11,'re-mined src','sources/heavy.md','re_mined','ingested')""")
rm = con.execute("SELECT parity_file_path FROM sources WHERE id=11").fetchone()[0]
check("re_mined row still carries a parity path", rm == "sources/heavy.md")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)

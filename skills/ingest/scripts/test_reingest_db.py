#!/usr/bin/env python3
"""DB-level regression fixtures for re-ingest triage + publication-date semantics
(2026-05-30). These guard the schema + transaction invariants the SKILL.md triage flow
depends on. Run with any python3 (no pymupdf needed):

    python3 lore-plugin/skills/ingest/scripts/test_reingest_db.py

Builds a throwaway db from the canonical schema.sql and asserts:
  d1. status is plain TEXT now (accepts 'reingesting'; no CHECK rejects an unknown value).
  d2. date_published_precision CHECK still rejects an out-of-set value.
  d3. teardown DELETE-by-source_id keeps the FTS external-content index correct
      (search returns only the surviving source's passages).
  d4. crash-stale FTS rowid cross-check (T8) detects a desync and rebuild repairs it.
  d5. forced mid-transaction error with `.bail on` leaves ZERO orphaned rows (atomicity).
  d6. T6 snapshot gate (ingest-validate snapshot-check): teardown blocks (exit 1) when the
      T3 snapshot is missing/empty, proceeds (exit 0) when present+non-empty. This is the
      machine guard behind the T8 resume branch (snapshot present -> recoverable).
"""

import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA = HERE.parents[2] / "shared" / "schema.sql"

PASS = "\033[32mPASS\033[0m"
FAIL = "\033[31mFAIL\033[0m"
results = []


def check(name, cond, detail=""):
    results.append((name, cond))
    mark = PASS if cond else FAIL
    print(f"  [{mark}] {name}" + (f"  - {detail}" if detail and not cond else ""))


def fresh_db(path):
    con = sqlite3.connect(path)
    con.executescript(SCHEMA.read_text())
    con.execute("PRAGMA trusted_schema=ON")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def seed_source(con, sid, name, status="ingested"):
    con.execute(
        "INSERT INTO sources (id, source_name, parity_file_path, status, ingested_at) "
        "VALUES (?,?,?,?,datetime('now'))",
        (sid, name, f"sources/{name}.md", status),
    )


def main():
    print("Re-ingest DB invariants:")
    with tempfile.TemporaryDirectory() as d:
        dbp = str(Path(d) / "t.db")

        # d1: status is plain TEXT, accepts 'reingesting'.
        con = fresh_db(dbp)
        seed_source(con, 1, "alpha", status="reingesting")
        con.commit()
        got = con.execute("SELECT status FROM sources WHERE id=1").fetchone()[0]
        check("d1. status accepts 'reingesting' (CHECK dropped)", got == "reingesting")

        # d2: date_published_precision CHECK still enforced.
        rejected = False
        try:
            con.execute("UPDATE sources SET date_published_precision='bogus' WHERE id=1")
        except sqlite3.IntegrityError:
            rejected = True
        check("d2. date_published_precision CHECK rejects out-of-set value", rejected)
        con.execute("UPDATE sources SET date_published='2023-06-06', "
                    "date_published_precision='stated' WHERE id=1")
        con.commit()

        # d3: teardown DELETE-by-source_id keeps FTS correct.
        seed_source(con, 2, "beta")
        con.executemany(
            "INSERT INTO passages (source_id, heading, anchor, snippet) VALUES (?,?,?,?)",
            [(1, "alpha-head", "p1", "conversion uplift in alpha"),
             (2, "beta-head", "p1", "conversion uplift in beta")],
        )
        con.commit()
        con.execute("DELETE FROM passages WHERE source_id=1")  # teardown of source 1
        con.commit()
        rows = con.execute(
            "SELECT p.source_id FROM passages_fts f JOIN passages p ON p.id=f.rowid "
            "WHERE passages_fts MATCH 'conversion'"
        ).fetchall()
        check("d3. FTS index correct after teardown DELETE (only surviving source)",
              rows == [(2,)], f"rows={rows}")

        # d4: crash-stale FTS detected by a rowid cross-check; rebuild repairs.
        # KEY PROPERTY: with external-content FTS5 (content='passages') a COUNT(*) or MATCH against
        # passages_fts reads THROUGH to the base table, so those can't see a missing-index row. The
        # reliable, version-independent detector is to compare base rowids against the FTS shadow
        # `passages_fts_docsize` table directly: any base passage whose id is absent from docsize is
        # un-indexed. (The FTS5 2-arg `('integrity-check', 1)` command needs SQLite >= 3.45.0 and
        # errors on older builds, so it is NOT a portable detector.)
        # Reproduce a half-applied write: insert a base row WITHOUT the AFTER INSERT trigger firing.
        con.execute("DROP TRIGGER passages_ai")
        con.execute(
            "INSERT INTO passages (source_id, heading, anchor, snippet) "
            "VALUES (2,'orphan-head','p9','conversion uplift never indexed')"
        )
        con.commit()
        con.close()

        def fts_stale_count(db_path):
            """Number of base passages rows missing from the FTS shadow index. 0 == in sync."""
            c = sqlite3.connect(db_path)
            try:
                (n,) = c.execute(
                    "SELECT count(*) FROM passages p "
                    "WHERE NOT EXISTS (SELECT 1 FROM passages_fts_docsize d WHERE d.id = p.id)"
                ).fetchone()
                return n
            finally:
                c.close()

        check("d4. crash-stale FTS detected by rowid cross-check", fts_stale_count(dbp) > 0)

        # d4b: rebuild repairs it; the cross-check then reports zero stale rows.
        con = sqlite3.connect(dbp)
        con.execute("PRAGMA trusted_schema=ON")
        con.execute("INSERT INTO passages_fts(passages_fts) VALUES('rebuild')")
        con.commit()
        con.close()
        check("d4b. rebuild repairs the stale FTS index", fts_stale_count(dbp) == 0)

        # d5: forced mid-transaction error with `.bail on` -> zero orphaned rows.
        # Drive the real sqlite3 CLI (the SKILL writes via heredoc, not the py driver).
        dbp2 = str(Path(d) / "t2.db")
        con2 = fresh_db(dbp2)
        con2.commit()
        con2.close()
        # Heredoc: .bail on, BEGIN, insert a source, then a passage with a BAD source_id
        # (FK violation). With .bail on the CLI must abort before COMMIT -> no rows land.
        script = (
            ".bail on\n"
            "PRAGMA trusted_schema=ON;\n"
            "PRAGMA foreign_keys=ON;\n"
            "BEGIN;\n"
            "INSERT INTO sources (id, source_name, parity_file_path, status, ingested_at) "
            "VALUES (99,'orphan-test','sources/x.md','ingested',datetime('now'));\n"
            "INSERT INTO passages (source_id, heading, anchor, snippet) "
            "VALUES (12345,'bad','p1','dangling fk');\n"  # 12345 has no parent -> FK error
            "COMMIT;\n"
        )
        proc = subprocess.run(["sqlite3", dbp2], input=script,
                              capture_output=True, text=True)
        con3 = sqlite3.connect(dbp2)
        src_left = con3.execute("SELECT COUNT(*) FROM sources WHERE id=99").fetchone()[0]
        con3.close()
        check("d5. forced FK error under `.bail on` -> zero orphaned sources rows",
              src_left == 0, f"sources_left={src_left} stderr={proc.stderr.strip()[:80]}")

        # d5b: LIGHTWEIGHT PATH. A single_draw source writes parity_file_path = NULL
        # (2026-06-06 nullable migration). Pre-migration (NOT NULL) this INSERT would raise.
        conL = fresh_db(str(Path(d) / "light.db"))
        conL.execute(
            "INSERT INTO sources (id, source_name, parity_file_path, capture_mode, "
            "skipped_figures, status, ingested_at) "
            "VALUES (50,'single-draw',NULL,'single_draw',0,'ingested',datetime('now'))"
        )
        conL.commit()
        rowL = conL.execute(
            "SELECT parity_file_path, capture_mode FROM sources WHERE id=50").fetchone()
        check("d5b. single_draw row accepts parity_file_path = NULL", rowL[0] is None)
        check("d5b. capture_mode persists single_draw", rowL[1] == "single_draw")
        conL.close()

        # d6: T6 snapshot gate. Drive the real ingest-validate snapshot-check (the SKILL
        # invokes it by exit code before teardown). Pure-stdlib subcommand -> plain python3.
        validate = str(HERE / "ingest_validate.py")

        def snapshot_check(snap_path):
            return subprocess.run(
                [sys.executable, validate, "snapshot-check", str(snap_path)],
                capture_output=True, text=True,
            ).returncode

        snap_dir = Path(d)
        missing = snap_dir / ".gamma.pre-reingest.md"
        check("d6a. snapshot MISSING -> teardown blocked (exit 1)",
              snapshot_check(missing) == 1)

        empty = snap_dir / ".delta.pre-reingest.md"
        empty.write_text("   \n\t\n", encoding="utf-8")  # whitespace-only == empty
        check("d6b. snapshot EMPTY/whitespace -> teardown blocked (exit 1)",
              snapshot_check(empty) == 1)

        present = snap_dir / ".epsilon.pre-reingest.md"
        present.write_text("---\nsource_name: epsilon\n---\nbody text\n", encoding="utf-8")
        check("d6c. snapshot PRESENT+non-empty -> teardown proceeds (exit 0)",
              snapshot_check(present) == 0)

    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed.")
    if failed:
        print("FAILED: " + ", ".join(failed))
        sys.exit(1)
    print("All DB invariant checks passed.")


if __name__ == "__main__":
    main()

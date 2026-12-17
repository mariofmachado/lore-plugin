"""Drift guard: the documented "Write: ingest a source" INSERT in shared/db-helpers.md
must list every WRITABLE sources column (the full set minus the auto `id`). This is the
db-helpers analogue of verify_schema_match.py: schema.sql is the authority, the doc must
track it. The plugin is being actively built out, so columns WILL keep being added; this
test fails loudly when one is added without updating the documented INSERT pattern."""
import re
import sqlite3
from pathlib import Path

SHARED = Path(__file__).resolve().parents[3] / "shared"
SCHEMA = SHARED / "schema.sql"
DB_HELPERS = SHARED / "db-helpers.md"


def _writable_sources_columns():
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA.read_text())
    cols = [r[1] for r in con.execute("PRAGMA table_info(sources)").fetchall()]
    con.close()
    return [c for c in cols if c != "id"]   # id is auto, never in the INSERT


def _documented_insert_columns():
    text = DB_HELPERS.read_text()
    # Grab the column list between `INSERT INTO sources` and the `VALUES` keyword,
    # inside the fenced SQL block of the "Write: ingest a source" section.
    m = re.search(r"INSERT INTO sources\s*\((.*?)\)\s*VALUES", text, flags=re.DOTALL)
    assert m, "could not locate the documented `INSERT INTO sources (...) VALUES` block"
    col_blob = m.group(1)
    # Normalize whitespace/newlines, then split on commas.
    cols = [c.strip() for c in col_blob.replace("\n", " ").split(",")]
    return [c for c in cols if c]


def test_documented_insert_covers_every_writable_column():
    writable = set(_writable_sources_columns())
    documented = set(_documented_insert_columns())
    missing = writable - documented
    extra = documented - writable
    assert not missing, f"db-helpers INSERT omits writable sources columns: {sorted(missing)}"
    assert not extra, f"db-helpers INSERT lists non-existent sources columns: {sorted(extra)}"

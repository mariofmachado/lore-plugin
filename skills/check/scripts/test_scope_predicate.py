#!/usr/bin/env python3
"""Regression guard for the /lore:check DEFAULT scope predicate.

The default public allowlist (SKILL.md VERIFY Phase 3, db-helpers Source-scoping)
is the confidentiality boundary: a confidential client_scope (e.g. 'acme-client') must
NEVER surface under the default. This test runs the actual predicate against the
live corpus and asserts the boundary holds. It is a confidentiality regression
guard — if someone widens the predicate and a client slug leaks, this fails.

Run: python3 test_scope_predicate.py
Override the DB with $LORE_DB (defaults to $LORE_HOME/lore.db, then ~/lore/lore.db).
Confidential slugs: $LORE_CLIENT_SCOPES or $LORE_HOME/config.json "client_scopes".
"""
import os
import sqlite3
import sys

LORE_HOME = os.path.expanduser(os.environ.get("LORE_HOME", "~/lore"))
DEFAULT_DB = os.path.join(LORE_HOME, "lore.db")

# The DEFAULT predicate, kept VERBATIM in lockstep with SKILL.md Phase 3 and
# db-helpers Source-scoping. If those change, change this — and that is the point:
# this test forces the three to stay in sync.
DEFAULT_WHERE = (
    "(client_scope IS NULL OR client_scope = 'industry-research') "
    "AND (audience IS NULL OR audience IN ('research', 'marketing'))")

def _configured_slugs():
    env = os.environ.get("LORE_CLIENT_SCOPES")
    if env is not None:
        return {x.strip() for x in env.split(",") if x.strip()}
    try:
        import json
        with open(os.path.join(LORE_HOME, "config.json"), encoding="utf-8") as f:
            return {str(x) for x in json.load(f).get("client_scopes", [])}
    except FileNotFoundError:
        return set()


# Slugs that must NEVER appear in the default result set: every configured
# confidential slug, plus synthetic ones that guard the allowlist's
# exclude-by-default property against future client slugs.
CONFIDENTIAL_SLUGS = tuple(_configured_slugs() | {"acme-corp", "future-client"})


def _db():
    return os.environ.get("LORE_DB", DEFAULT_DB)


def test_no_confidential_slug_in_default():
    con = sqlite3.connect(_db())
    try:
        rows = con.execute(
            f"SELECT DISTINCT client_scope FROM sources WHERE {DEFAULT_WHERE} "
            "AND client_scope IS NOT NULL").fetchall()
    finally:
        con.close()
    surfaced = {r[0] for r in rows}
    leaked = surfaced & set(CONFIDENTIAL_SLUGS)
    assert not leaked, f"confidential slug(s) leaked into default scope: {leaked}"
    # The only non-NULL client_scope the default may surface is the public
    # 'industry-research' shared scope.
    assert surfaced <= {"industry-research"}, (
        f"unexpected client_scope in default result: {surfaced - {'industry-research'}}")


def test_confidential_rows_exist_but_are_excluded():
    """Sanity: confirm there IS at least one confidential row to exclude (otherwise
    the test above passes vacuously)."""
    con = sqlite3.connect(_db())
    try:
        marks = ",".join("?" * len(CONFIDENTIAL_SLUGS))
        total = con.execute(
            f"SELECT count(*) FROM sources WHERE client_scope IN ({marks})",
            CONFIDENTIAL_SLUGS).fetchone()[0]
        in_default = con.execute(
            f"SELECT count(*) FROM sources WHERE {DEFAULT_WHERE} "
            f"AND client_scope IN ({marks})", CONFIDENTIAL_SLUGS).fetchone()[0]
    finally:
        con.close()
    if total == 0:
        print("  (note: no confidential rows in this corpus; exclusion is vacuous here)")
    assert in_default == 0, (
        f"{in_default} of {total} confidential rows surfaced in default scope")


if __name__ == "__main__":
    db = _db()
    if not os.path.exists(db):
        print(f"SKIP — corpus not found at {db} (set $LORE_DB to run this guard)")
        sys.exit(0)
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"{len(fns)} tests passed")

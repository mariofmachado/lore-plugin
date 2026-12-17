#!/usr/bin/env python3
"""Regression tests for the lightweight single_draw ingest gate + capture_mode validator
(2026-06-07). Standalone — runs with any python3, NO pytest (pytest is not in the plugin
venv, so the pytest-style test_frontmatter_check.py cannot run there):

    python3 lore-plugin/skills/ingest/scripts/test_single_draw_gate.py

Covers the two pieces shipped with the lightweight path that had ZERO coverage:
  A. frontmatter-check --capture-mode single_draw --row-json  (the row+snippet gate)
  B. validate-capture-mode                                    (the routing-value gate)

The load-bearing case is A4: the literal "84%" failure mode the ethos exists to stop.
The gate's scope-token check is a PRESENCE check, not a weld proof, so A4 PASSES the
script (exit 0) by design after the 2026-06-07 honesty fix — but the payload MUST mark
weld=unverified so nothing downstream reads exit 0 as "the weld was machine-verified."
That marker is what these tests pin; the real weld enforcement is the human weld-test in
SKILL.md / posture-rules.md, not this script.
"""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "ingest_validate.py"

PASS = "\033[32mPASS\033[0m"
FAIL = "\033[31mFAIL\033[0m"
results = []


def check(name, cond, detail=""):
    results.append((name, cond))
    mark = PASS if cond else FAIL
    print(f"  [{mark}] {name}" + (f"  - {detail}" if detail and not cond else ""))


def _sd(row):
    """Run the single_draw frontmatter-check on a row dict; return (exit_code, payload)."""
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "frontmatter-check",
         "--capture-mode", "single_draw", "--row-json", json.dumps(row)],
        capture_output=True, text=True,
    )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        payload = {"_raw": proc.stdout, "_stderr": proc.stderr}
    return proc.returncode, payload


def _cm(value=None, omit=False):
    """Run validate-capture-mode; return (exit_code, payload). omit=True passes no flag."""
    cmd = [sys.executable, str(SCRIPT), "validate-capture-mode"]
    if not omit:
        cmd += ["--capture-mode", "" if value is None else value]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        payload = {"_raw": proc.stdout, "_stderr": proc.stderr}
    return proc.returncode, payload


# A complete, valid single_draw row: scope welded into the snippet, spine present.
COMPLETE_ROW = {
    "source_name": "World Clinic Survey 2024",
    "source_tier": 2,
    "source_type": "secondary",
    "domain": "public-health",
    "confidence": "medium",
    "population": "outpatient clinics",
    "geography": "global",
    "date_published": "2024",
    "date_published_precision": "stated",
    "freshness_contract": "frozen",
    "status": "ingested",
    "snippet": "Outpatient clinics worldwide saw 8.45B visits globally in 2024 (World Clinic Survey).",
}


def _row(**overrides):
    r = dict(COMPLETE_ROW)
    r.update(overrides)
    return r


def main():
    # === A. single_draw frontmatter-check ===

    # A1. complete row, scope welded -> proceed.
    code, p = _sd(COMPLETE_ROW)
    check("A1. complete row + welded scope -> exit 0", code == 0 and p.get("ok") is True, p)

    # A2. each required field missing -> fail closed + named.
    from importlib.util import spec_from_file_location, module_from_spec
    spec = spec_from_file_location("ingest_validate", SCRIPT)
    mod = module_from_spec(spec)
    spec.loader.exec_module(mod)
    for field in mod.ROW_REQUIRED_SINGLE_DRAW:
        code, p = _sd(_row(**{field: ""}))
        ok = code == 1 and field in (p.get("missing") or [])
        check(f"A2. missing {field} -> exit 1 + named", ok, p)

    # A3. snippet absent -> fail closed (the snippet IS the floor for single_draw).
    row = _row()
    del row["snippet"]
    code, p = _sd(row)
    check("A3. missing snippet -> exit 1", code == 1 and "snippet" in (p.get("missing") or []), p)

    # A4. THE 84% CASE. Number not welded; population absent from snippet; only a stray
    # geography token "US" sits in an unrelated clause. The script CANNOT prove the weld,
    # so it proceeds (exit 0) — but it MUST flag weld unverified, never claim "welded".
    eighty_four = _row(
        population="SSO logins", geography="US",
        snippet="In the US market overview, the headline figure was 84% authorization rate.",
    )
    code, p = _sd(eighty_four)
    check("A4a. 84% case still exits 0 (script can't prove the weld)", code == 0, p)
    check("A4b. 84% case payload marks weld UNVERIFIED (no false 'welded' claim)",
          p.get("weld") == "unverified", p)
    check("A4c. payload does NOT assert the scope is welded",
          "welded into snippet" not in json.dumps(p), p)

    # A5. no scope token anywhere in snippet -> fail closed (presence check still bites).
    code, p = _sd(_row(snippet="The headline figure was 84% authorization rate."))
    check("A5. zero scope token in snippet -> exit 1", code == 1, p)

    # A6. bad freshness_contract -> fail closed.
    code, p = _sd(_row(freshness_contract="excluded"))
    check("A6. freshness_contract=excluded -> exit 1", code == 1, p)

    # A7. unparseable --row-json -> exit 2 (usage), not a crash.
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "frontmatter-check",
         "--capture-mode", "single_draw", "--row-json", "{not json"],
        capture_output=True, text=True,
    )
    check("A7. unparseable row-json -> exit 2", proc.returncode == 2, proc.stdout)

    # === B. validate-capture-mode ===

    code, p = _cm("single_draw")
    check("B1. single_draw -> exit 0", code == 0 and p.get("ok") is True, p)

    code, p = _cm("re_mined")
    check("B2. re_mined -> exit 0", code == 0 and p.get("ok") is True, p)

    # Empty / absent normalizes to re_mined (the 13 legacy rows + schema default).
    code, p = _cm(None)
    check("B3. empty -> exit 0, normalized re_mined",
          code == 0 and p.get("capture_mode") == "re_mined", p)
    code, p = _cm(omit=True)
    check("B4. flag omitted -> exit 0, normalized re_mined",
          code == 0 and p.get("capture_mode") == "re_mined", p)

    # The typo that silently routed to the heavy path before this gate existed.
    code, p = _cm("single-draw")
    check("B5. 'single-draw' typo -> exit 1 (fail closed)", code == 1, p)

    code, p = _cm("foo")
    check("B6. unknown value -> exit 1 (fail closed)", code == 1, p)

    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed.")
    if failed:
        print("FAILED: " + ", ".join(failed))
        sys.exit(1)
    print("All single_draw gate checks passed.")


if __name__ == "__main__":
    main()

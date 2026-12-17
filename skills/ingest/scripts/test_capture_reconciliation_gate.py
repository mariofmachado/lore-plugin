"""Regression tests for the capture_reconciliation tally gate (2026-07-29).

WHY THIS EXISTS
---------------
`capture_reconciliation` was REQUIRED-PRESENT but its CONTENT was never validated:
`missing = [k for k in FRONTMATTER_REQUIRED if not fields.get(k, "").strip()]` only
asserted the string was non-empty, so "pages: 28, sections: 14, tables: 12" and
"pages: 999, sections: banana" passed identically.

Corpus audit 2026-07-29 across 26 ingested PDF sources with parity copies + originals:
  - page counts:  26/26 CORRECT  (machine-derived; reconcile A.1 checks the (pNN) anchors)
  - table counts: 11/26 wrong by >2x (eyeballed, ungated -- wrong since the first source)
The split is the diagnosis: every machine-derived field was right, the one eyeballed
field was wrong for months across multiple operators. Same failure SHAPE as the PASS-3
bug (a guard keyed on ZERO rather than less-than-expected) and the A.4 hole (a baseline
that cannot audit the extraction that produced it): the gate answered a cheaper question
than the one that mattered, and returned green.

SCOPE (corrected the same day -- read before extending these tests):
`capture_reconciliation` is a HUMAN-READABLE NOTE, not a coverage gate. Coverage is owned by
A.1 (page anchors), A.4 (paste sidecar baseline) and A.6 (independent get_text baseline).
The first version of this fix ALSO gated `pages` against the PDF and told operators to always
pass `--original`; it was demoted the same day after measuring that A.1 already derives page
coverage and catches a simulated 14-of-28-page truncation unaided. `--original` survives as an
OPTIONAL spot-check, so the tests below still cover it, but it is not a required step.

What these tests actually protect:
  - The tally must be WELL-FORMED: a countable number at the head of each component, so a
    guess cannot hide behind prose.
  - `tables`/`sections`/`figures` accept an explicit `not-counted` sentinel, because they have
    NO trustworthy machine baseline. pymupdf `find_tables` was measured and REJECTED as a gate
    input: 167 tables on a 61-page slide deck (counting chart gridlines), 1 on a 40-page
    academic paper. THIS SENTINEL IS THE PART THAT ADDRESSES THE ROOT CAUSE: operators
    estimated because the format demanded a number and gave them no way to say "I did not
    count this." An honest "not counted" is a value; an invented number is corruption. Same
    pattern as date_of_data ("n/a") and date_published_precision ("ingestion_fallback").
  - `pages` may not be a sentinel for a PDF (say what it is); a web source has no pages, so
    `pages: n/a (web)` is correct there.
  - Real corpus tally FORMS keep parsing (the corpus_forms block). The first parser split on
    every comma and failed 54 legitimate parity copies, because the rule came from an
    assumption about the format instead of a measurement of it. Those forms are pinned so a
    future tightening cannot silently re-break them.
"""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "ingest_validate.py"

FM = """\
---
source_name: "Test Source"
source_url: "https://example.com/report.pdf"
source_tier: 2
source_type: platform-disclosure
domain: ecommerce
confidence: medium
population: "test population"
geography: "global"
comparison_basis: "test basis"
date_of_data: "2025"
date_published: "2026"
date_published_precision: stated
source_format: pdf
freshness_contract: frozen
original_path: originals/test.pdf
capture_reconciliation: {tally}
status: ingested
ingested_at: "2026-07-29"
---

# Body
(p1) some words here for the body.
"""


def _write(tmp, tally):
    p = tmp / "parity.md"
    p.write_text(FM.format(tally=tally), encoding="utf-8")
    return p


def _run(path, pdf=None):
    cmd = [sys.executable, str(SCRIPT), "frontmatter-check", str(path)]
    if pdf is not None:
        cmd += ["--original", str(pdf)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return proc.returncode, proc.stdout


def _pdf(tmp, pages):
    """Synthesize a real PDF in-process (no fixture dependency -- the portability
    lesson from test_paste_first.py, which silently skipped without one specific PDF)."""
    import pymupdf
    d = pymupdf.open()
    for i in range(pages):
        pg = d.new_page()
        pg.insert_text((72, 72), f"page {i + 1} body text")
    out = tmp / "test.pdf"
    d.save(str(out))
    d.close()
    return out


def main():
    import tempfile
    failures = []

    def check(name, cond, detail=""):
        if cond:
            print(f"  PASS  {name}")
        else:
            print(f"  FAIL  {name} {detail}")
            failures.append(name)

    print("capture_reconciliation tally gate")

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        pdf5 = _pdf(tmp, 5)

        # --- 1. malformed / unparseable tallies fail closed ---
        rc, out = _run(_write(tmp, '"banana"'))
        check("garbage tally fails closed", rc == 1 and "tally_problems" in out, f"rc={rc} {out[:160]}")

        rc, out = _run(_write(tmp, '"sections: 4"'))
        check("tally with no pages: key fails closed", rc == 1, f"rc={rc} {out[:160]}")

        rc, out = _run(_write(tmp, '"pages: abc"'))
        check("non-numeric pages fails closed", rc == 1, f"rc={rc} {out[:160]}")

        rc, out = _run(_write(tmp, '"pages: 0"'))
        check("zero pages fails closed", rc == 1, f"rc={rc} {out[:160]}")

        # --- 2. a well-formed tally still passes with no --original (back-compat) ---
        rc, out = _run(_write(tmp, '"pages: 41, sections: 4"'))
        check("well-formed tally passes without --original", rc == 0, f"rc={rc} {out[:160]}")
        check("no --original reports pages_verified false",
              rc == 0 and json.loads(out).get("pages_verified") is False, out[:160])

        # --- 3. optional spot-check: pages must match the actual PDF when --original is given.
        # Redundant with A.1 (which owns page coverage) -- kept because the flag exists. ---
        rc, out = _run(_write(tmp, '"pages: 5"'), pdf5)
        check("correct page count passes against the PDF", rc == 0, f"rc={rc} {out[:200]}")
        check("verified pass reports pages_verified true",
              rc == 0 and json.loads(out).get("pages_verified") is True, out[:200])

        rc, out = _run(_write(tmp, '"pages: 14"'), pdf5)
        check("WRONG page count FAILS when --original is supplied",
              rc == 1 and "tally_problems" in out, f"rc={rc} {out[:220]}")
        if rc == 1:
            j = json.loads(out)
            blob = json.dumps(j)
            check("mismatch names both claimed and actual", "14" in blob and "5" in blob, blob[:220])

        # --- 4. not-counted sentinel: honest absence beats an invented number ---
        rc, out = _run(_write(tmp, '"pages: 5, sections: not-counted, tables: not-counted"'), pdf5)
        check("not-counted sentinel accepted for unverifiable components", rc == 0, f"rc={rc} {out[:200]}")
        check("sentinel surfaced in output",
              rc == 0 and json.loads(out).get("tally_not_counted"), out[:200])

        # sentinel is NOT a blanket opt-out: pages still has a real baseline and must be real
        rc, out = _run(_write(tmp, '"pages: not-counted, tables: not-counted"'), pdf5)
        check("pages: not-counted is REJECTED (pages has a true baseline)", rc == 1, f"rc={rc} {out[:200]}")

        # a wrong pages count is not rescued by sentinels elsewhere in the tally
        rc, out = _run(_write(tmp, '"pages: 99, sections: not-counted"'), pdf5)
        check("sentinel elsewhere does not excuse a wrong page count", rc == 1, f"rc={rc} {out[:200]}")

        # --- 5. real counts still allowed (the gate does not force the sentinel) ---
        rc, out = _run(_write(tmp, '"pages: 5, sections: 10, tables: 27, figures: 0"'), pdf5)
        check("explicit real counts still pass", rc == 0, f"rc={rc} {out[:200]}")

        # --- 6. method annotation allowed (naming the provenance of a soft count) ---
        rc, out = _run(_write(tmp, '"pages: 5, tables: 27 [find_tables heuristic], figures: 0"'), pdf5)
        check("bracketed method annotation on a soft count passes", rc == 0, f"rc={rc} {out[:200]}")

        # --- 6b. REAL CORPUS FORMS must pass (measured across 78 parity copies, 2026-07-29).
        # The corpus annotates tallies heavily and those annotations contain commas and colons.
        # A naive split(",") shredded 37 of 78 legitimate files. Strictness belongs on the
        # NUMBER, not on the operator's prose: `sections: 8 (H2)` is an HONEST record.
        corpus_forms = [
            '"pages: 1 (web), sections: 5, tables: 0, figures: 0"',
            '"pages: 1 (web), sections: 8 (H2), tables: 2, figures: 0"',
            '"pages: 5, sections: 6 (store nav: Campaign, Limited Time Offers), tables: 1, figures: 0"',
            '"pages: 41, sections: 4 (01-04, all captured) plus intro, tables: 3, figures: 17"',
            '"pages: 54, sections: 5 (+ refs/appendix pointers), tables: 8, figures: 2"',
            '"pages: 7, sections: 1 (single interview article), tables: 0, figures: 0"',
            '"pages: 28, figures: 0 (decorative/UI art; values in the text layer)"',
            '"pages: 1 (single ~65,500px logical page; sections 01-06), tables: 0, figures: 4"',
        ]
        for form in corpus_forms:
            rc, out = _run(_write(tmp, form))
            check(f"corpus form passes: {form[:52]}...", rc == 0, f"rc={rc} {out[:200]}")

        # an annotated sentinel is still a sentinel
        rc, out = _run(_write(tmp, '"pages: 5, tables: not-counted (no reliable baseline)"'), pdf5)
        check("annotated not-counted sentinel accepted", rc == 0, f"rc={rc} {out[:200]}")

        # but a value that is PURE PROSE with no number still fails
        rc, out = _run(_write(tmp, '"pages: 5, sections: Abstract+Intro+Method"'), pdf5)
        check("pure-prose value with no leading number fails", rc == 1, f"rc={rc} {out[:200]}")

        # and an annotation never rescues a WRONG pages count
        rc, out = _run(_write(tmp, '"pages: 99 (web), sections: 5"'), pdf5)
        check("annotated but wrong pages still fails", rc == 1, f"rc={rc} {out[:200]}")

        # --- 6c. WEB sources have no pages: `pages: n/a` is the HONEST answer there.
        # The pages-sentinel ban is PDF-only. Rejecting it for web was this gate's own version
        # of the mistake it exists to catch (a rule from assumption, not from the data): 11 of
        # 74 corpus parity copies legitimately declare `pages: n/a (web)`.
        web_fm = FM.replace("source_format: pdf", "source_format: web").replace(
            "original_path: originals/test.pdf\n", "")
        wp = tmp / "web.md"
        wp.write_text(web_fm.format(tally='"pages: n/a (web), sections: 7, tables: 0, figures: 0"'),
                      encoding="utf-8")
        rc, out = _run(wp)
        check("web source may declare pages: n/a", rc == 0, f"rc={rc} {out[:220]}")

        # ...but a PDF may not (it has a real baseline)
        rc, out = _run(_write(tmp, '"pages: n/a (web), sections: 7"'), pdf5)
        check("PDF source may NOT declare pages: n/a", rc == 1, f"rc={rc} {out[:220]}")

        # --- 6d. ';' segment separator tolerated (used by a few parity copies) ---
        rc, out = _run(_write(tmp, '"pages: 5; sections: 6; tables: 1; figures: 0"'), pdf5)
        check("semicolon-separated tally parses", rc == 0, f"rc={rc} {out[:220]}")

        # --- 7. a missing/unreadable --original is a usage error, never a silent pass ---
        rc, out = _run(_write(tmp, '"pages: 5"'), tmp / "nope.pdf")
        check("missing --original file exits 2 (not a silent pass)", rc == 2, f"rc={rc} {out[:200]}")

        # --- 8. the pre-existing gate still works (no regression) ---
        rc, out = _run(_write(tmp, '""'))
        check("empty tally still fails as a missing required field",
              rc == 1 and "missing" in out, f"rc={rc} {out[:200]}")

    print()
    if failures:
        print(f"{len(failures)} FAILURE(S): {failures}")
        sys.exit(1)
    print("all capture_reconciliation gate tests passed")


if __name__ == "__main__":
    main()

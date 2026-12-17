# /lore: Quality Gates (single source of truth)

## Contents

- Gate A: Capture-fidelity gate (run by ingest, before the db write)
- Gate B: 6-point claim map (run by ingest per quantitative figure; re-run during antagonistic review of synthesis documents)
- Gate C: Whole-document read (run by check's VERIFY and by any synthesis work, before EVERY edit group, every session)
- Gate D: Antagonistic review (run on any synthesis document before it is delivered/indexed; manual until a report skill earns a build)
- Gate E: Trust certification (run by check; the user certifies)
- Gate F: IP-protection + claims-trace + no-em-dash (run by check, before any outward-facing draft ships)
- Inference rule (R10): run by check and by synthesis work
- Early-warning signals (the pipeline is decaying if...)


This file carries lore's gate pipeline. It is the institutional knowledge of what went
wrong before; do not trim it without a replacement.

Each skill loads this file and runs only its phase's slice:

| Gate | Run by |
|---|---|
| Capture-fidelity gate + 6-point claim map | `/lore:ingest` |
| Antagonistic review (8-mistakes checklist + bypass-signal list) | manual synthesis work (report = open slot; see handoff-contracts.md) |
| Whole-document read gate (tier/threshold enumeration) | `/lore:check` (VERIFY Phase 1), manual synthesis work |
| Trust certification (the user read-through before `status=quality_passed`) | `/lore:check` (advance to `verified` only; the user certifies) |
| IP-protection + claims-trace + no-em-dash | `/lore:check` (outward-facing artifacts) |
| Inference rule (trace-to-passage, `[INFERENCE]` tag) | `/lore:check`, manual synthesis work |

Root cause this pipeline addresses: **process failures, not model capability
failures.** A more capable model does not catch a denominator error without a gate
that forces re-reading the parity copy and checking the denominator. Gates are the fix;
model upgrades are not.

---

## Gate A: Capture-fidelity gate (run by ingest, before the db write)

The parity `.md` is the source of truth, and every later read goes to the parity
copy, never back to the original. So the original's format (live URL, PDF, scanned
image, whitepaper, spreadsheet, paywalled page) does not matter after ingest. Two
things matter, both decided once at ingest:

1. **Was the original captured faithfully into the parity `.md`?** This is a yes/no,
   not a standing classification.
   - **PASS:** the full text/tables/figures were transcribed into the parity copy at
     the fidelity `parity-template.md` requires. Ingest proceeds.
   - **FAIL:** the original could not be read in full (JS SPA that renders nothing
     fetchable, a garbled or partial OCR of a scan, a paywall with no local artifact).
     STOP. Report what was missing. Do NOT write a half-fidelity parity copy: a
     partial copy that looks complete is the dangerous failure, because every later
     read trusts it. Get a clean local artifact (PDF, screenshot, saved page) and
     re-run, or skip the source.

   **Which gate owns coverage (read this before adding a new one).** Coverage is enforced by
   three machine checks, each with a distinct baseline. Know which one owns a question before
   writing a fourth: a redundant gate was added on 2026-07-29 and had to be demoted the same
   day.

   | Gate | Question it answers | Baseline | Applies to |
   |---|---|---|---|
   | **A.1** contiguous-gap | Did every page land in the body? | the PDF's real page count vs the `(pNN)` anchors | PDF |
   | **A.4** paste-landed | Did the whole paste transfer into the parity body? | the `<slug>.paste.json` sidecar word count | PDF (web with `--web-baseline-words`) |
   | **A.6** clean-review | Is the parity body faithful to the SOURCE? | an independent `get_text` read, a different code path from the paste | PDF |

   A.6 is the one that answers the fidelity question, because its baseline cannot inherit the
   paste's blind spot. A.1 is the one that catches truncation: verified 2026-07-29 by
   simulating a 14-of-28-page truncation, which A.1 named page by page with no tally involved.

   **`capture_reconciliation` is a human-readable note, NOT a coverage gate.** Record the
   tally for a reader of the parity copy: `pages: <n>, sections: <n|not-counted>, tables:
   <n|not-counted>, figures: <n|not-counted>`. COUNT what you record (never estimate it), and
   the parity copy must account for every unit you counted (a table either transcribed or
   explicitly noted `[UNREADABLE: <why>]` / `[UNVERIFIED: <why>]`, never silently dropped).
   But the field feeds nothing: 0 references in the check skill, and no citable claim has ever
   rested on it. Do NOT treat it as evidence of a reconciled capture, and do not build a gate
   on it — A.1/A.4/A.6 above already own coverage with real baselines.
   - **Any component you cannot count, declare `not-counted`.** `sections`/`tables`/`figures`
     have no trustworthy machine baseline (pymupdf `find_tables` was measured and rejected:
     167 "tables" on a 61-page slide deck, 1 on a 40-page academic paper), so each is a
     hand count, optionally naming its method (`tables: 27 [find_tables heuristic]`), or the
     sentinel. **An honest `not-counted` is a value; an invented number is corruption** (same
     rule as `date_of_data: n/a`). `pages` may not use the sentinel for a PDF; a web source
     has no pages, so `pages: n/a (web)` is correct there.
   - `frontmatter-check` checks the tally is well-formed so a guess cannot hide behind prose.
     Its `--original` flag will spot-check `pages` against the PDF, but that is OPTIONAL and
     redundant with A.1 — a convenience, not a gate.

   **The generalizable lesson (2026-07-29).** Page counts were 26/26 correct while table
   counts were 11/26 wrong by more than 2x, in the same corpus, by the same operators. The
   difference was not care: `pages` was machine-derived and cross-checked elsewhere, `tables`
   was eyeballed and checked only for non-emptiness. Two rules come out of it:
   - **A required-present-but-unvalidated field is worse than an absent one, because it reads
     as verified.** Same failure SHAPE as the PASS-3 bug (a guard keyed on ZERO rather than
     less-than-expected) and the A.4 hole (a baseline that cannot audit the extraction that
     produced it): each answered a cheaper question than the one that mattered, and returned
     green. When adding a field, decide up front — machine-checkable (gate it), or judgment
     (give it an honest-absence sentinel)? "Required but unchecked" always rots.
   - **Before adding a gate, check whether an existing gate already owns the question.** The
     first fix for this field gated `pages` against the PDF and told operators to always pass
     `--original`; A.1 already did that job, better. The reflex to add a checker was right in
     shape and wrong here.
2. **Does the parity copy point unambiguously back to the original?** `source_url`
   holds the URL when one exists; for PDFs / images / scans, the local path to the
   original artifact is ALSO recorded (`sources.original_path`) so the pointer is
   never dead even if a URL rots. Both are mirrored in the parity frontmatter.

`sources.source_format` records WHAT the original was (`web` / `pdf` / `scanned-image`
/ `spreadsheet` / `whitepaper`) so a report can weight a clean PDF against a rough
OCR'd scan. It is a provenance note, not a gate: a `scanned-image` that captured
faithfully still PASSES.

**The MAF / AppMagic lesson still holds, restated:** a fetch that returns HTTP 200
with only JS rendering instructions captured NOTHING, so it FAILS the fidelity gate.
HTTP 200 was never the signal; faithful capture is. The fix then and now: get the
local artifact and transcribe from it.

---

## Gate B: 6-point claim map (run by ingest per quantitative figure; re-run during antagonistic review of synthesis documents)

The v1.3.0 4-point map plus scope preservation (R3). Every quantitative claim:

1. **Number appears** in the source.
2. **Denominator matches** what the claim will say. MAU, DAU, payers, and installs
   are NOT interchangeable. (The AppsFlyer 2-5% figure described whale concentration
   within the payer cohort, not MAU-to-payer conversion: a denominator error that
   survived multiple passes.)
3. **Direction correct.**
4. **Attributed title matches** the title as it appears ON the source, copied
   verbatim, NOT reconstructed from the URL slug. For a `web` source this is the page
   title. For a `pdf` / `scanned-image` / `whitepaper` (no URL slug, often no HTML
   title) the title is the cover page, masthead, or running header, transcribed
   verbatim; for a `spreadsheet`, the document title or the source tab/sheet name.
   There is always an on-artifact title to copy; never invent one from the filename.
5. **Qualifiers match.** "Up to X" is a ceiling, not an average. "X% average"
   requires a mean.
6. **Scope preserved** through synthesis (the population/geography/comparison_basis
   qualifiers survive into how the claim is used).
7. **Figure framing present** (figures only, `has_table=1`): the passage carries the
   Framing / Scope / Units / Footnote line per `parity-template.md`, all non-empty
   (`none` where genuinely N/A). A tabulated figure missing any of these FAILS this
   gate. This is the AppMagic-YoY guard.

**DOI rule** (applies to sources that HAVE a DOI): confirm the paper *title +
authors* match, not just journal-level
resolution. (A sub-agent once confirmed a DOI resolved to the right journal but the
wrong paper.) For a source with NO DOI (most PDFs, scans, web pages), the rule is
N/A; the title + authors are still transcribed verbatim from the artifact (point 4
above and the `authors` frontmatter field) so the source is identifiable without it.

---

## Gate C: Whole-document read (run by check's VERIFY and by any synthesis work, before EVERY edit group, every session)

Fires before any edit group in any session, including follow-up sessions weeks
later. The benchmark tier-overlap bug happened in exactly this scenario.

Required actions (not just "re-read"):

1. **Structural tier audit:** explicitly list ALL tier definitions, thresholds, and
   ranges as a written enumeration before editing. The list makes conflicts visible;
   mental recall does not. This is the precise failure mode the gate intercepts.
2. **Consistency check:** does any planned edit conflict with any item on the list?
   Does a section change create tension with a section that will not be edited?
3. **Bridge planning:** for each edit, identify adjacent sections affected and plan
   bridging language in the SAME edit group. Deferring the bridge is not acceptable.
4. **One whole-doc read per edit group.** Multiple rounds each need their own re-read.

---

## Gate D: Antagonistic review (run on any synthesis document before it is delivered/indexed; manual until a report skill earns a build)

Hard stop before any document is indexed or delivered. Three passes:

**Citation integrity:** re-OPEN every cited parity copy (the source of truth) and
re-run the full 6-point claim map against the located section: do not rely on session
memory, and do not skim the db snippet. The parity copy, not the original, is what you
re-read; the original was consulted once at ingest and never again. Re-fetch the
ORIGINAL only when the parity copy itself is in doubt (a suspected capture-fidelity
miss): that is a Gate-A re-verification, recorded as such, not a routine step. Check
confidence level: "up to X%" is a ceiling.

**Internal consistency:** enumerate all tier definitions and thresholds; check for
overlaps. Check for contradicting claims across sections written in different
sessions.

**Narrative cohesion:** read intro to conclusion; does the argument hold end-to-end
after all edits? Identify transition seams between sections edited at different times.

### Source C's 8 common research mistakes (checklist, not prose)

Run as explicit checklist items in this gate:

1. Synthesizing before extracting structured data (skip the extract step and the
   comparison is built on memory, not the source). NOTE: the skill split structurally
   prevents this. Ingest IS the extract step (structured fields + one-finding-per-
   passage, transcription only, no conclusions); report IS the synthesize step and
   only ever runs against already-extracted passages + parity copies. This checklist
   item is the verification that no synthesis leaked into ingest and no report
   conclusion floats free of an extracted passage. Do not confuse it with the ingest
   extraction posture ("transcription, not analysis"): that rule keeps ingest pure;
   this rule keeps report grounded. Both push the same direction. The split is only
   "structural" if these two concrete checks pass, so run them: (a) every ingest
   passage is transcription-only (`has_inference=0`); a passage with `has_inference=1`
   in a parity copy means analysis leaked into ingest. (b) every report conclusion
   names the passage(s) it rests on; a conclusion that names no passage is built on
   memory, not the source.
2. Sequential source-by-source summary instead of thematic synthesis.
3. Treating an aggregate/secondary source as if it were the primary.
4. Ignoring methodology differences when comparing figures across sources.
5. Losing population/scope qualifiers between source and claim.
6. Over-weighting a single vivid case study against controlled data.
7. Not distinguishing correlation framing from causal framing in the source.
8. Failing to surface what the corpus is silent on (treating absence as agreement).

### Bypass-signal list (the highest-risk failure modes)

| Bypass | Description |
|---|---|
| Title-as-claim | Fetch returns an SPA; claim written from the URL slug title anyway |
| Aggregate source swap | Primary is paywalled; a news article cited instead without verifying it |
| Same domain, wrong year | Number exists on the page, but the page was updated; data year not verified |
| Denominator blindness | "X% of consumers" confirmed, but scope (e.g. US mobile shoppers 18-34) not checked against use |
| Mental re-read | Doc re-read while focused on the target section; adjacent tiers received but not processed |
| Antagonist-mode on weak claims only | Review challenges uncertain-sounding claims; confident claims treated as self-evident |

---

## Gate E: Trust certification (run by check; the user certifies)

The agent NEVER sets `status='quality_passed'`. the user sets it after a read-through.
Skills may advance a source `ingested` -> `verified` only. The flag is a human
confirmation artifact, not an agent output.

**Trust exception (check VERIFY only):** a source already at `status='quality_passed'`
does not need re-verification when `/lore:check` resolves a claim to it; the prior certification
covers it. A NEW claim not present in a certified source goes through Gates A and B
independently. Any source added mid-draft requires independent verification before
its sentence is written; no batch-at-start verification covers later additions.

---

## Gate F: IP-protection + claims-trace + no-em-dash (run by check, before any outward-facing draft ships)

- **IP-protection:** apply the operator's IP rule from `context-profile.md`. Typical
  shape: the framework and the diagnosis are public; the scoring engine (weights,
  formulas, score bands, prioritization logic) is not. Test: does this let a reader
  reproduce the paid method without hiring you? If yes, it stays internal.
- **Claims-trace:** every factual claim in the draft traces to a parity-copy passage
  (via lore.db). No floating claims.
- **No em dashes** in any outward-facing output. Use colons, commas, parentheses,
  periods, or semicolons. `--` is not a valid substitute either.

---

## Inference rule (R10): run by check and by synthesis work

Two inference types, one mechanism:

- **Synthesis inference** (synthesis documents): combining sources to surface what none states
  alone.
- **Explanatory inference** (drafts): framing findings for readers.

Both MUST: (a) trace to at least one parity-copy passage, and (b) be marked
`[INFERENCE]` in working drafts so antagonistic review can audit the leap. In a
report the tag stays visible. In published content the tag is stripped only after
Gate D sign-off (the antagonistic review is the verifier; "verified" means the leap
survived Gate D's audit against the cited passage, not that it merely reads well).
No inference floats free of a passage. Passages carrying a tagged derivation set
`passages.has_inference = 1`, and that flag stays 1 permanently even after the
visible tag is stripped: it is the audit trail that an inference was made and
checked, not a temporary draft marker.

---

## Early-warning signals (the pipeline is decaying if...)

- Gate A skipped: a parity copy is written with gaps it does not flag (missing
  tables, "see original for figure"); a parity copy exists for a source that FAILED
  capture (its text is the URL title or meta description, not the body); the
  `capture_reconciliation` tally is missing or does not match what the parity copy
  contains; a scan is ingested without confirming the OCR is complete and legible.
- Gate C skipped: a follow-up session begins with targeted edits before a full-doc
  read; "just need to fix the X section" before any whole-doc read; partial reads
  immediately followed by edits.
- Gate D bypassed in spirit: review only challenges claims that *feel* uncertain;
  cohesion check verifies grammar rather than argument integrity.
- Gate A decaying in practice: parity copies stop recording the original artifact
  path for non-web sources; ingests record `source_url` only and leave no local
  pointer back to a PDF/scan original.

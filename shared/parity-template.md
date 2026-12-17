# Parity-Copy Template (the source of truth)

## Contents

- How the body is produced (paste-first)
- Fidelity rules
- Provenance classes in the body (name which one each value is)
- File structure
- How this maps to lore.db passages


The parity copy is a full-fidelity markdown reproduction of a source. It is the
truth; lore.db only points into it. The standard: a parity copy is complete enough
that no one ever needs to re-read the original to verify a claim from it.

`/lore:ingest` writes one parity copy per source to
`$LORE_HOME/sources/<slug>.md`. `/lore:check` (and any
synthesis work) reads it for full context after lore.db search points to it.

## How the body is produced (paste-first)

The prose body is a **verbatim paste of the tool output**, not hand-written transcription.
`/lore:ingest` runs `ingest_validate.py paste-pdf` (PDF) or the web capture cascade, and
pastes the result with its `(pNN)` page anchors intact. The text floor (full prose, every
section in source order, tables already rendered as markdown, correct reading order) is
mechanical and carries ZERO model inference. The model does NOT read pages and re-type
them. Its only authored contribution to the body is the **chart-patch** (below): values
plotted as pixels inside a chart, which no text tool can read.

## Fidelity rules

- **The full text is reproduced by the paste**, not summarized. Every section, source
  order, page anchors `(pNN)` preserved. Do not edit, condense, or reorder the paste.
- **Every table** comes through the paste already as a markdown table.
- **Every figure / chart / graph is tabulated BENEATH the pasted prose that references
  it, WITH its full surrounding context.**
  Images cannot be faithfully reproduced in text, so extract the underlying data
  (the values plotted as pixels) into a markdown table placed directly under the
  pasted prose that references the figure. If exact chart values are not readable,
  recover in order (caption → adjacent table → the pasted prose above the chart) before
  recording a readable approximation tagged `[APPROX FROM FIGURE]` — this tag is
  CHART-ONLY and is the one place inference is allowed. **A number printed in the pasted
  body text is a transcribed fact: never tag it `[APPROX FROM FIGURE]` or `[UNVERIFIED]`,
  and never "fill" a chart value from world-knowledge.** **A figure's meaning is not
  the bars alone.** Before tabulating, capture every framing signal around it:
  - The **section title / heading above** the figure (it often scopes the figure, e.g.
    which genre it applies to).
  - **YoY vs absolute vs indexed** framing (a "+7.6%" axis is YoY, not a level; record which).
  - **Footnotes on the same page** (denominator notes like "MAU-implied", scope like
    "top-10 US titles", vintage like "2021 data").
  - The **axis labels, units, and any legend** (what is actually being measured).
  This is a hard rule because a past session tabulated an AppMagic figure's bars but
  missed that it was YoY, missed the page footnote, and missed the genre in the
  section title. The numbers were right and the meaning was wrong.
- **Every figure caption, footnote, and methodology note** is preserved verbatim.
- **Preserve qualifiers in place:** sample size (n), population, geography,
  comparison basis, date of data collection, and any "up to / average / median"
  framing stay attached to the figure they qualify.
- **No interpretation in the parity copy.** It is a faithful copy. Synthesis and
  inference happen later, in reports, and are traced back to passages here.
- **No em dashes**, even when transcribing: substitute a comma, colon, period or
  parentheses. Note `[em dash in original]` only if the punctuation choice is
  itself material.

## Provenance classes in the body (name which one each value is)

The body carries values from up to three provenance classes. Two were always named; the
third is named here so a hand-read number can never be laundered into apparent tool-capture
fidelity.

1. **Tool-paste (the floor).** The verbatim paste of tool output (`paste-pdf` / the web
   cascade). Zero model inference. This is most of the body. **SPLICE it, never RE-TYPE it.**
   A 99%-faithful retype still drops a clause or flattens curly quotes, and the A.4 word-floor
   gate CANNOT see a 6-word drop on a 1,000-word baseline (src 72: four paste-fidelity defects
   passed every mechanical gate because the body was retyped, not spliced). The cheap self-check
   the word-floor is missing: a **line-level containment diff** — every non-empty line of the
   capture output must appear verbatim in the parity body. Run it as an antagonistic self-review
   after ANY parity write. (A mechanical A.5 line-coverage check is a logged backlog candidate;
   until it ships, splice + the manual line-diff is the floor.)
2. **Chart-patch `[APPROX FROM FIGURE]`.** Values read off chart geometry that no text tool
   can read. The ONE place inference is allowed, CHART-ONLY (never on body text).
3. **Operator-observed (gated) `[operator-observed: LOGIN-GATED]`.** Primary data a human
   read in-client behind a login/VIP wall the scraper could not reach. This is legitimate
   primary capture, but it is NEITHER a tool-paste NOR a chart-patch, so it must be:
   - **tagged explicitly** in the body (`[operator-observed: LOGIN-GATED]`) so it is never
     mistaken for tool-captured text;
   - flagged `low_confidence` on the source (step 5);
   - **corroborated** wherever possible and the corroboration recorded (arithmetic, a
     screenshot, a second reading). (Example: a login-gated base
     rate confirmed by arithmetic, web total minus the captured bonus.)
   The danger this guards: a hand-read number silently mixed into the paste floor reads as
   tool-capture fidelity it does not have.

## File structure

```markdown
---
# These map to lore.db `sources` columns (the queryable facts):
source_name:      "<exact source / page / paper title, copied from the source>"
source_url:       "<canonical URL or DOI; or "none" for a genuinely local-only doc with NO upstream URL (internal client PDF/deck) — valid ONLY when original_path is present. Never blank.>"
source_tier:      <1 | 2 | 3>
source_type:      "<peer-reviewed | commissioned | platform-disclosure | case-study | practitioner | secondary>"
domain:           "<ecommerce | legal | ...>"
confidence:       "<your source-strength judgment (rubric per-skill cycle)>"
population:        "<who the source studied>"
geography:         "<where the data was sampled, incl. geo-specific behavior e.g. SEA>"
jurisdiction:     "<legal domain only: US | EU | Global | country; omit for ecommerce>"
comparison_basis:  "<what figures are measured against>"
date_of_data:     "<when the data was COLLECTED, not when published>"  # often genuinely absent (a qualitative/undated vendor post has no collection window). If there is none, write the canonical sentinel "n/a" (also accepted: not-found / unknown / undisclosed) — an explicit "no collection date" is correct and passes the gate. NEVER leave it blank (a silent blank fails closed) and NEVER invent a filler date. Distinct from date_published, which has its own ingestion_fallback rung.
date_published:   "<when the source was PUBLISHED; year-only \"YYYY\" if the document states only a year, else YYYY-MM-DD>"  # frontmatter carries the stated value in the stated precision. Year-only stated stays "YYYY" here and is stored YYYY-01-01 in the db. NEVER use a weaker rung (pdf_metadata) to add a month/day the stated date does not supply.
date_published_precision: "<stated | pdf_metadata | ingestion_fallback>"  # MUST equal the db rung. 'stated' = printed in the document (outranks all). 'pdf_metadata' = PDF /CreationDate fallback. 'ingestion_fallback' = no date found, used ingested_at. Frontmatter and db must agree on BOTH value and rung.
source_format:    "<web | pdf | scanned-image | spreadsheet | whitepaper>"
freshness_contract: "<frozen | point_in_time>"  # 'frozen' = immutable by nature (dated PDF/paper/archived article): the never-re-read promise holds. 'point_in_time' = a live URL that can change silently: captured as a dated snapshot. 'excluded' is NEVER written here (a refused source has no parity copy). A URL never auto-resolves to 'frozen' (false-frozen is the dangerous direction); only an explicit signal (archive host) or human override does.
date_snapshot:    "<YYYY-MM-DD capture date; REQUIRED when freshness_contract: point_in_time, omit for frozen>"
original_path:    "<originals/<slug>.<ext> if there is a local original; omit for pure-web sources with a live URL>"
capture_reconciliation: "pages: <n>, sections: <n|not-counted>, tables: <n|not-counted>, figures: <n|not-counted>"  # A human-readable tally for the reader; NOT a coverage gate. Coverage is owned by reconcile A.1 (the (pNN) page anchors), A.4 (the machine-written <slug>.paste.json word baseline), and A.6 clean-review (an independent get_text baseline) -- never by this line, and do not build a new gate on it (tried 2026-07-29, demoted same day as redundant with A.1). COUNT whatever you record here; never estimate it. Any component you cannot count, declare `not-counted` -- an honest "not-counted" is a value, an invented number is corruption (same rule as date_of_data "n/a"). sections/tables/figures have no trustworthy machine baseline (pymupdf find_tables was measured and REJECTED: 167 "tables" on a 61-page slide deck, 1 on a 40-page paper), so each is a hand count, optionally naming its method (`tables: 27 [find_tables heuristic]`), or the sentinel. `pages` may not use the sentinel for a PDF; a web source has no pages, so `pages: n/a (web)` is correct there. Whatever you DO count must be accounted for in the parity copy or explicitly noted [UNREADABLE/UNVERIFIED] per Gate A. frontmatter-check verifies this line is well-formed (so a guess cannot hide behind prose); its --original flag spot-checks `pages` but is OPTIONAL and redundant with A.1.
status:           "ingested"
ingested_at:      "<YYYY-MM-DD>"
# These live in frontmatter for the human reader but are NOT db columns and are NOT
# queryable. They are read ONLY by opening this file. To find a source BY one of these
# dimensions, FTS-search passages.snippet (the dimension is in the snippet text), then
# open the located parity section. The db never indexes these fields.
authors:          "<author(s); confirmed for the DOI rule; read by opening, never queried>"
genre:            "<game genre(s): Match-3 | 4X | RPG | Gacha | ... ; list all that apply>"
lifecycle_stage:  "<D1/D7/D30/D90/D365 or early/mid/late, per the source>"
platform:         "<iOS | Android | both>"
---

# <Source Title>

> Provenance: captured <date> from <web | pdf | scanned-image | spreadsheet |
> whitepaper>. Original at <source_url and/or originals/<slug>.<ext>>. This parity
> copy is the source of truth; the original is the verifiable pointer-back.

<!-- SNAPSHOT WARNING: include the block below ONLY when freshness_contract: point_in_time.
     A frozen source omits it entirely. This makes the parity copy self-describing about
     staleness independent of the db (R5). -->
> ⚠ Point-in-time snapshot, captured <date_snapshot>. The live page at the URL above can
> change silently; the figures here are accurate AS OF that capture date, not necessarily
> now. Re-ingest before relying on any number that must be current.

## <Section heading exactly as in source>

(pNN)
<Pasted full text of the section, verbatim from paste-pdf / the capture cascade, with its
page anchor(s). Tables already rendered as markdown by the paste. Do not re-type or edit.>

**Figure N: <caption verbatim>** (chart-patch, tabulated BENEATH the pasted prose above)

Framing, Scope, Units, and Footnote(s) below are MANDATORY and non-empty for every
tabulated figure (this is the AppMagic-YoY guard: the framing changed the meaning of
the numbers, and it lived in a section title + a footnote, not in the chart). If a
field genuinely does not apply, write `none` explicitly: never leave it blank. A
figure passage (`has_table=1`) that ships with any of these blank FAILS Gate B.

Framing: <YoY | absolute | indexed>. Scope: <genre / region / "top-10 US titles">.
Units: <what the axis measures>. Footnote(s): <verbatim, or "none">.

| <axis / category> | <value> |
|---|---|
| ... | ... |

<Footnotes for this section, verbatim.>

## Methodology

<Verbatim methodology: sample, method, dates, limitations.>

## Extracted comparable fields (structured, BEFORE synthesis)

Extract these BEFORE any synthesis (Source C's core point). Each becomes a passage in
lore.db. Capture per-finding qualifiers in place; do NOT flatten them into the db.

- **Sample size:** <n, or "not disclosed">
- **Sample type:** <who/what was sampled, e.g. "top-100 US grossing titles", "survey respondents 18-34">
- **Key variables:** independent (<what was varied/compared>) and dependent (<what was measured>)
- **Primary findings:** <each finding WITH its qualifiers: denominator (MAU/DAU/installs), geography, genre, lifecycle stage, YoY-vs-level, ceiling-vs-average>
- **Limitations acknowledged:** <verbatim limitations the source states>
- **Denominator note:** <the basis for each rate; this is per-figure, lives here not in a column>
```

## How this maps to lore.db passages

Each meaningful section / figure / extracted finding becomes one `passages` row:

- `heading` = the section heading (verbatim).
- `anchor` = page number (PDF) or markdown anchor (the heading slug) so the reader
  can jump straight to it in this file.
- `snippet` = the passage text WITH its qualifiers intact (the extracted figure and
  its surrounding context live here; there is no separate value/claim column).
- `has_table` = 1 if the passage tabulates a figure/chart/table.
- `has_inference` = 0 in a parity copy (parity copies carry no inference; inference
  is added later in reports/content and tagged there).

Write the parity file to disk FIRST, then record `sources.parity_file_path` and the
passage rows in one transaction (see db-helpers.md, all-or-nothing write).

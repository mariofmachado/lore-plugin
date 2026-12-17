# lore:ingest — extraction posture (shared HARD RULES)

## Contents

- Extraction posture (HARD RULES, not deferred)
- The prose-first posture rules (prose-drop guard)
- Two-pass verification (HARD RULE — ALL ingest, lightweight AND heavy)
- Passage granularity (HARD RULE: search quality depends on it)


Loaded by BOTH the ingest controller (single-file mode) and the ingest-worker (batch).
These are HARD RULES, not deferred. They frame every capture and every write.

## Extraction posture (HARD RULES, not deferred)

Scraping and parity-copy creation run on the **strongest available frontier model**
(latest Opus or its flagship successor, e.g. Fable 5 — no downgrade without a fidelity
benchmark). This OVERRIDES Source C's "Sonnet for extraction" suggestion: ingestion is
the one place an error contaminates everything downstream, so use the strongest model.

**The text floor is mechanical, not visual.** The prose body of the parity copy is a
verbatim paste of the tool output (`paste-pdf` for PDFs, the capture cascade for web).
The model does NOT read pages and re-type them. The only place the model exercises
extraction judgment is the chart-patch (R2): values plotted as pixels inside a chart,
which no text tool can read. Everything else is paste.

- **Do not hallucinate.** If a value is not in the source, it is not in the parity copy.
- **Do not infer.** Ingestion is transcription, not analysis. The only permitted
  inference is reading approximate values off a chart (tagged `[APPROX FROM FIGURE]`,
  CHART-ONLY: never apply this tag to plain body text).
- **Operator-observed gated data is a THIRD provenance class, tagged not laundered.**
  Primary data a human read in-client behind a login/VIP wall the scraper could not reach
  is legitimate primary capture, but it is NEITHER tool-paste NOR chart-patch. Tag it
  `[operator-observed: LOGIN-GATED]`, raise `low_confidence`, and corroborate where possible
  (arithmetic, screenshot, second read). Never mix a hand-read number silently into the
  paste floor — that launders it into apparent tool-capture fidelity. Full rule:
  parity-template.md "Provenance classes in the body."
- **Prefer high precision over high recall.** A faithfully captured 80% beats a
  90%-captured-with-errors. When unsure, mark it `[UNVERIFIED]` rather than assert it.
- **Take a breath: capture a figure's full context before its numbers** (section
  title, YoY-vs-level framing, footnotes, units). See parity-template.md figure rule.

## The prose-first posture rules (prose-drop guard)

The failure behind these rules inverted an 80%-prose deck into a chart archive: it flagged plain
body-text numbers as `[UNVERIFIED]`, told the reader to re-read the original, and
fabricated tables from world-knowledge. Every fact it "lost" was in the text layer the
whole time. These rules make that structurally impossible:

1. **Prose-first.** Most sources are mostly prose. The pasted text floor is the body of
   the parity copy. Charts are a patch ON TOP of it, not the main event.
2. **Body-text-is-fact.** A number printed in running text (`$6.8B`, "top-5 = 50%",
   "$7.99-$9.99") is a transcribed fact, full stop. It is NEVER `[UNVERIFIED]` or
   `[APPROX FROM FIGURE]` — those tags are reserved for values read off chart geometry.
3. **Unreadable-chart recovery order.** When a chart value is hard to read, recover in
   this order before flagging: (a) the chart's caption, (b) an adjacent table, (c) the
   pasted prose directly above/around the chart. Only after all three fail do you write
   `[UNVERIFIED]` + raise a flag.
4. **No world-knowledge fill.** NEVER fill a chart value, a region table, or a list
   from training knowledge. If it is not in the source, it does not exist. A
   fabricated-but-plausible value is the worst possible failure here.
5. **Completeness is judged on the FULL capture, never a preview.** This is rule 2's
   mirror image: there, captured prose was wrongly flagged `[UNVERIFIED]`; here, captured
   prose is wrongly assumed ABSENT. A `head -c` / `head -n` peek answers "did anything come
   back," never "is the capture complete." Before concluding a value is missing, grep the
   WHOLE captured text for the expected payload — never infer absence from the first few KB.
   (Seen in practice: a price table read as "not captured" off a 2,500-char preview
   of a 17KB scrape; it was in the capture all along.) There is no mechanical guard for this
   (an `--expect` token check was rejected — the value is unknowable until after the capture
   it would check); it is hard reading discipline. Read to the end, or grep the file.

## Two-pass verification (HARD RULE — ALL ingest, lightweight AND heavy)

Trust at cite-time is earned by reading twice, not once. This is the preventive form of the
"attributions are leads, not facts" learning (two-pass catches a
mis-attribution BEFORE the write, not after the fact).

**What two-pass actually guards (and what it does NOT).** Be honest about its reach. Outside
figure/parity work, the two passes read the SAME captured artifact, so they catch **transcription
drift** — that the snippet was copied faithfully and the same wording survives a second read.
They do NOT catch **capture error** (the scrape was thin/wrong) or **fabrication**, because both
reads inherit the same blind spot. Two failure modes are owned elsewhere, not here:
- **Whole-page absence** (gating, thin render, empty stub) is caught mechanically at capture
  (`capture.py classify()` — 404/paywall/login-redirect/SPA-no-body/empty-stub).
- **Sub-page absence** (a value present in the full capture but judged missing from a preview —
  the preview-window failure) has NO mechanical guard. It is held by the full-capture reading discipline
  (prose-first rule 5 / pipeline-core step 1): grep the WHOLE capture before concluding a value is
  absent. An `--expect` token check was considered and rejected — the value is unknowable until
  after the capture it would check. Where the two passes ARE somewhat independent (a chart read off
  pixels twice), the second read does real adversarial work; that is the figure rule below.
This note REFRAMES scope; it does not weaken the MATCH rule. The rule stands exactly as written.

- **Text claims (web AND PDF): two passes MUST MATCH to confirm.** The catalogued
  `passages.snippet` is the wording that survived two matching reads of the source. A mismatch
  between the two passes is a **stop-and-resolve**, never a pick-one — re-read until the two
  agree or the claim is dropped.
- **Tables = text, NOT figures.** Table cells are parseable values, so a table falls under the
  two-pass TEXT rule, not the figure rule. (Do not conflate tables with charts: a chart is
  pixels, a table is values.)
- **Figures (web AND PDF): confident-read OR skip.** A chart that cannot be confidently parsed
  (too small, 10-20 overlapping series) is NOT forced into a claim. Land on a confident read, or
  skip the figure. Text citations are preferred over figures anyway, so a skip is usually no real
  loss.
  - **Radial / map / bubble infographics ALWAYS need a visual read — never trust linearized
    picture-text from one.** Picture-text extracted from a non-linear layout (region bubble map,
    radial chart) comes out in DOM order, not visual order, so label→value pairing silently
    transposes (seen in practice: two region labels swapped against their numbers). The linearized order is never
    trustworthy as pairing; read the figure visually and confirm each label sits on its own value.
  - **Text-as-pixels is the chart-patch rule applied to PROSE.** When slide/figure text lives in
    an image layer (curves, rasterized bullets) the text tool returns it empty or garbled (tell: a
    content slide with ~10-35 words). Treat it like a chart-patch: visual read + two passes + an
    explicit `[VISUAL READ NOTE: ...]` provenance bracket in the parity body + a `low_confidence`
    flag. The chart-patch definition covers pixel-only content generally, not just chart values.
  - **Dense cohort heatmaps: capture the latest cohort column, not the full grid.** A 16-group ×
    N-month heatmap (~192 cells) is disproportionate to transcribe in full and per-month is rarely
    the cited unit. Default: chart-patch the most-recent-month column as canonical; do not
    over-transcribe the whole grid, and do not skip it as unparseable (one report had six of these).
- **A skip is not catalogued per-figure, but the COUNT is recorded.** Do NOT log each skipped
  figure (that catalogues absence / over-machinery). DO record HOW MANY were skipped on the
  source: set `sources.skipped_figures = N` (or, if kept out of schema, one `review_notes` flag
  "N figures skipped as unparseable"). **Why the count is load-bearing:** without it, a source
  where 3 of 17 figures were parsed reads as COMPLETE — a silent coverage gap. The aggregate
  count is the honest "treat this source's figure coverage as partial" signal; the individual
  figures are not. A `single_draw` source typically has 0 figures, so N is usually 0/absent
  there; the count matters most on `re_mined` chart-dense sources.

## Passage granularity (HARD RULE: search quality depends on it)

The db is only a search engine; its precision is only as good as the passages.
**Every meaningful finding, figure, and section becomes its own passage row**, with:
- a `heading` that names what the passage is about (FTS weights heading 5x),
- a `snippet` that carries the finding WITH its qualifiers in the text (denominator,
  geography, subgroup, period, YoY-vs-level, ceiling-vs-average, measurement-setting; for
  client-internal sources also the claim-owner — "per Acme's internal roadmap" — and any
  `[DISPUTED: ...]` correction, per pipeline-core's weld scope-axis list), and
- the `anchor` (page / heading) so a reader jumps straight to it in the parity copy.
Do not write one giant passage per source: that makes search useless. One finding,
one passage. Dimensions (subgroup, study arm, industry) are searchable BECAUSE they live in
the snippet text, not because they are columns.

**The failure mode this prevents: section-level capture.** A 41-page report with 4
sections and 17 figures gets ~20+ passages, NOT 5 (one per section + about-data).
Section-level capture is the dominant failure when running this pipeline under a
slim/isolated context (e.g. dispatched worker) — the rules above are NOT
self-enforcing; the model must deliberately walk every figure and section. If the
output has roughly one passage per top-level section, you have failed this rule.
A `review_notes` flag count near zero on a chart-dense PDF is the corroborating
signal: a chart-dense source produces multiple `approx_from_figure` flags by
construction (one per chart whose values were read off pixels). Zero flags +
section-level passages = re-run with figure-by-figure intent.

**Worked example (a 41-page industry report, 4 sections, 17 figures):**
- 4 section-takeaway passages (one per section's "Key takeaways" intro)
- 1 "About the data" / scope-caveat passage
- 1 definitions / terminology intro passage
- 17 figure passages (Fig 1.1-1.6, 2.1-2.2, 3.1-3.6, 4.1-4.3 — count them,
  it is 17, not 18), each its own row with the chart's finding in the snippet
  AND a `review_notes` row flagging it `approx_from_figure` if values were read
  off chart geometry (typically 6-8 of the 17 figures qualify)
- 1 `figure_framing` flag for the whole-source caveat that the sample is the publisher's own customers
- 2-3 `unverified` flags for specific anomalies (units mislabel, [SIC] typos,
  label mismatches)
- **Total: ~23 passages, ~9-11 review_notes.** Anything materially below this for
  a chart-dense vendor PDF is a granularity failure, not a "cleaner" capture.

**CARVE-OUT: this granularity rule applies to `re_mined` sources only.** The rule above
targets section-level capture of figure-dense, re-mined sources. A **`single_draw`** source
(the survey's re-mine judgment — one stat you take once) correctly produces **exactly ONE
passage**: the scope-welded snippet carrying that one number. For a `single_draw` source, one
passage is the right answer, NOT a granularity failure — do NOT re-run it demanding ~17. The
"near-zero review_notes" warning above also does not apply: a single_draw source typically has
0 figures, so 0 `approx_from_figure` flags is expected, not a thin-coverage signal. (The branch
is keyed on `capture_mode`, never on `source_format`: a dense web page is still `re_mined` and
still owes the full granularity.)

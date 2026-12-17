# The Lore Ethos — North Star

**Last updated: 2026-06-10**
**Status: living document.** This ethos refines as understanding grows. That refinement is evolution, not drift. Work done under the ethos — corrections, new modes, flagged failure patterns — is not drift either: it is signal *from* the ethos about what it actually demands in practice. The accreting record of that signal lives in `learnings.md`.

Read this before any lore-plugin development work. Every change to Lore checks against it. (Decision history that operationalizes the ethos lives in `dev-decisions.md`; the ingest *worklist* (which sources to capture) lives with your data at `$LORE_HOME/ingest-todo.md`, separate from this dev-knowledge.)

---

## What Lore is FOR

Lore exists to **concretely cite and source industry data, build a time-series history of trends, and feed the work that depends on it**: blog posts, social posts, resources, client docs, and backing any scoring method you sell against REAL data (public AND non-public). It was built for game monetization; nothing in it is game-specific except the examples.

Two clarifications on that sentence: **scoring backing** means reinforcing every scoring decision with corpus evidence, some of which may surface publicly under the IP gate; **the time-series history** means the corpus is time-aware (`date_published` is mandatory), not that a trends product exists — trend synthesis is expected to emerge in report work, not be sought out.

That is the whole job. Nothing earns a place in Lore unless it serves that. The test for any addition is *"does this serve what Lore is FOR?"* — never *"does this make the system more complete?"*

## The two load-bearing invariants

Two needs sit under everything. A claim in Lore must be:

1. **Searchable** — findable fast when writing. The DB's FTS over `passages` is what delivers this. A claim that can't be found when you need it does not serve the job.
2. **Sourced** — trustworthy when cited. This is the scope-welded-to-the-number invariant (below). A claim you can't trust at cite-time does not serve the job either.

These two are non-negotiable. Everything else in Lore is in service of them or is convenience.

## The unit of truth: the scoped claim

The unit of truth in Lore is **the scoped claim** — not the bare number, and not the source document.

A number severed from the scope that gives it meaning is a mis-citation waiting to happen. (The 84% case: a figure belonging to Smart Retry logic was picked up for SSO because the number traveled without its denominator.) So the invariant is sharp:

> **A claim's number can never be physically separable from the scope that disambiguates it.**

Concretely, the scope — denominator, population, geography, as-of date, and measurement setting (the context it was measured in: in-person vs online, B2B vs B2C, one game vs portfolio) — lives **inside the `passages.snippet` text**, welded into the same clause as the number. Not in adjacent columns where a future search can lift the number and lose the qualifier. A figure measured in the wrong setting is a mis-citation even when the number is right (an in-person payments figure cited for online checkout): channel is a scope axis, not a footnote.

- ❌ `47%`
- ❌ `47% unbanked`
- ✅ `47% of the Philippine population is unbanked (GCash 20th-anniversary release, Oct 2024)`

The structured columns (`population`, `geography`, `date_published`) exist for *filtering*. The snippet exists for *never-conflating*. Both carry the scope, redundantly, on purpose.

**Attribution is a scope axis when the source is a claim-maker, not a measurer (added 2026-06-10).** A claim from a client-internal document (a roadmap, an internal deck) is evidence of what the *client* believes or plans — not evidence about the world — so its owner welds into the snippet ("per Acme's internal roadmap, 2026-xx") and can never be lifted as market fact. And when we KNOW a source's claim is wrong or incomplete, the correction welds into the same snippet (`[DISPUTED: ... — see <finding>]`): a correction in an adjacent column is severable, and a severable correction is no correction. The fidelity gates verify what a source *says*; they cannot verify the source is *right*. The disputed-weld is the channel for operator knowledge the gates can't produce.

## Parity is convenience, not the invariant

The parity `.md` copy was originally a way to preserve scope by keeping the whole source so nothing got severed. It is the **expensive** way, and it does not even guarantee the result — a passage can still be mis-extracted from a faithful parity file.

The reframe: **the DB row is the retrieval substrate; the parity file is a separate archive convenience.** They were coupled by how the skill was built (the schema even forced it — `parity_file_path` was `NOT NULL` until the 2026-06-06 nullable migration), but they are logically separable. A `passages` row with welded scope can stand alone with no parity file behind it.

- A parity copy earns its keep when you will **re-mine** a source many ways: a 40-page chart-dense PDF you'll cite twenty times → transcribe it.
- A parity copy is ballast for a **single-draw** source: a blog post you want one sentence from → don't.
- The survey's **re-mine judgment** tells you which before you start (see `capture_mode` below) — *not* the source format.

The schema being `NOT NULL` was an artifact of how the skill was built, not evidence the file *should* exist. The ethos decides; the schema bends to the ethos.

## Ingest is a fact-checked lead-store, not the cite-time record

This is the premise the parity decision rests on, so it is named here rather than left implicit.

**A corpus row is a verified lead, not the final word.** Ingest fact-checks a claim *at capture* (the two-pass weld below) and welds its scope so it cannot be mis-pulled later. But the row is not the source of record a citation ultimately trusts: **downstream (`/lore:check`, plus the project's manual gates) re-grounds every claim against the live source before anything publishes**. The row's job is to be the *searchable, scoped lead* that tells the second pass exactly what to re-verify and where. This is the same spirit as "Lore informs, it does not decide," applied one level down: the row informs the cite; it is not the cite.

**Therefore the parity-file decision is RE-FETCHABILITY at fact-check time** — not format, not length, not claim count:
- **Live, stable URL → no parity file.** The second fact-check re-reads the live page anyway, so a stored snapshot is stale weight that pass *bypasses*, not safety. The welded passages are the lead; the URL is the re-verify target; `point_in_time` is the "re-verify before cite" flag.
- **Frozen / paywalled / fragile original (most PDFs, gated reports) → parity file.** The archive IS the re-read surface, because the original may not come back. Re-fetchability is the gate; a paywalled PDF fails it, so it earns a parity copy.

**The second fact-check is a premise, not a license.** "Someone re-grounds it later" must NEVER weaken capture fidelity — ingest still owes the first fact-check (the two-pass weld), in full, every time. The lead-store framing lowers what the *file* must preserve, never what the *capture* must verify.

> **Gap closed 2026-06-11 (was: "honest gap").** This re-grounding contract was a design commitment on downstream skills that were stubs; it is now machine-enforced by `/lore:check` (VERIFY Phase 4): a live-URL claim is re-fetched before its RESOLVED verdict counts, and a drifted or rotted page downgrades the claim to UNRESOLVED. The residual honesty: re-grounding runs only when check runs — a cite-path that bypasses check (an internal note, a quick email) is still trusting the row, so a live-URL row carries `point_in_time` precisely to force the question at cite time, and outward-facing/client work is gated through check by the deliverables protocol.

## Capture weight is two independent axes, neither of them format

How much a source earns at ingest is set by **two separate judgments**. Conflating them was a real error (caught ingesting the first multi-claim lightweight source, a vendor case study); keep them apart.

**Axis 1 — Granularity (always full, never gated).** Weld EVERY citable claim on a source into its OWN passage. This is the searchable+sourced invariant and the anti-conflation guard: a search must return the *one* stat it asked for with *its* scope, not a blob of five numbers the reader must re-disambiguate (that re-introduces the 84% failure at cite time). A one-stat source gets one passage; a five-stat prose page gets five. **Claim count is an output of the source, never a setting you choose.**

**Axis 2 — Parity.** Does the source need an archived parity file? **TWO independent triggers; either one earns it.**

**Trigger 1 — re-fetchability at fact-check time.** *Can the second fact-check (above) re-fetch this source at cite time?*
- **Live, stable URL → no parity file** (a `sources` row + the welded passages + `date_published` + any bias/staleness flag). The re-grounding pass re-reads the live page; a snapshot would be stale weight.
- **Frozen / paywalled / fragile original → parity file** (heavy path: survey → figure inventory → parity transcription). The archive is the only reliable re-read surface.

**Trigger 2 — the source's numbers live in IMAGES (added 2026-07-29, the user's call).** *Would re-reading this source at cite time mean re-reading a picture?* If the data sits in charts, graphs, or table images, the parity copy earns its place **even for a live, perfectly re-fetchable URL** — because what it stores is not a snapshot, it is a **TRANSLATION**: pixels rendered once into readable markdown tables + chart-patched figures with their Framing/Scope/Units/Footnote line.
- **The saving is token cost, and it compounds per citation.** Re-reading an image is expensive every single time; reading a markdown table is cheap every time. Chart-patching once and citing twenty times is the whole economic case for the heavy path. A prose page re-fetched cheaply has no such case.
- **This is why format is not the signal (see below):** a figure-dense live web page is `re_mined` *on this trigger alone*, and a prose-only PDF may still need parity only on trigger 1.
- **Practical test:** open the source and ask *where do the numbers I will cite physically live?* Body prose → trigger 2 does not fire. Chart pixels, graph axes, or a table rendered as an image → it fires, and the figures get tabulated beneath the prose that references them.

`capture_mode` records **only Axis 2** (the parity decision) — `single_draw` = no parity file, `re_mined` = parity file. It is recorded with a one-word rationale and is orthogonal to `source_format` and `source_type`. **Naming debt:** the value names read as if they set granularity ("one draw"); they do not. A genuinely multi-claim live-URL source (a vendor case study with five passages) is correctly `single_draw` because it needs no parity file. Read `single_draw` as "no parity," NOT "one passage." (The enum should eventually be `no_parity | parity`; deferred.)

**Format is NOT the signal for either axis.** The Unity gaming report (a JS-heavy, figure-dense *web page*) is `re_mined` (heavy parity path, ~17+ passages) — same path as a 41-page PDF — because it is figure-dense and re-mined many ways, not because it is a PDF. A one-stat Sensor Tower blog is `single_draw`. Same web format, opposite weight. "Short prose / no charts" is the format-proxy TRAP: it gives the right parity answer for a one-stat vendor post by luck and the WRONG answer for a long analytical essay with thirty partially-extracted claims (short-on-charts, yet it needs parity because the passages won't cover the re-mine). Decide parity by re-fetchability, granularity by what the source actually says — never by format.

## The weld test (run per-stat at ingest)

The anti-conflation invariant is enforced by judgment at ingest, governed by one test so it stays near-mechanical and doesn't rot into "skip it when busy":

> Read the claim as the lookup returned it. **Could this number be lifted out and attached to a different mechanism, population, or time window without anything in the sentence contradicting it?**
> - **Yes → severable →** fetch the source and copy the qualifying sentence verbatim into the snippet.
> - **No → already locked →** write it.

The 84% case fails loudly ("84% authorization rate" attaches equally to SSO, Smart Retry, or platform take — nothing objects), so it gets the fetch. "Pix reached 40% of e-commerce volume in Brazil in 2024" passes — you can't relocate that number without breaking the sentence.

## Two-pass verification (applies to ALL ingest)

Trust at cite-time is earned by reading twice, not once:

- **Text claims (web AND PDF; tables count as text): two passes must MATCH to confirm.** The catalogued `passages.snippet` is the wording that survived two matching reads. A mismatch between passes is a stop-and-resolve, not a pick-one. This is the preventive form of the rule "attributions are leads, not facts."
- **Figures (web AND PDF): confident-read OR skip.** A chart that can't be confidently parsed (too small, 10–20 series) is not forced into a claim. Land on a confident read, or skip. Text citations are preferred over figures anyway, so a skip is usually no real loss.
- **A skip is not catalogued per-figure, but the COUNT is recorded** on the source (`sources.skipped_figures`). Without the count, a source where 3 of 17 figures were parsed reads as complete — a silent coverage gap. The aggregate count is the honest "figure coverage is partial here" signal.

## Lore informs, it does not decide

Corpus data makes educated decisions, promotes findings, and seeds hypotheses that need further review. It is **never** cherry-picked to support a wanted answer, and **never** the sole basis of a research decision. This bites hardest downstream — on synthesis work (manual today; the open report slot) and on any draft grounded via `/lore:check` LOOKUP: a conclusion must rest on what the corpus actually holds in aggregate, not on the one passage that fits. The corpus is a decision-informant, not a decision-maker.

## Guardrails (the brake)

- **Do NOT deepen Lore by reflex.** A simpler answer is not worse.
- **Test every change against what Lore is FOR**, not against "make the system more complete."
- **Iterate, don't tunnel.** Lore is built iteratively — learn, compound, iterate. Deepening is allowed, but it is the move most likely to lose the thread: you start optimizing the machinery (parity rigor, schema breadth) and forget you were optimizing trustworthy-citation. So each iteration re-checks against the purpose *before* against completeness. The broader goal outranks the local improvement.
- **A faithful summary is not a substitute for a verbatim scoped claim.** Compression is exactly the operation that strips a number from its qualifier. Tools that summarize (e.g. `ce-web-researcher`) are good at *lookup*; they do not produce the catalogue record.

## How a source enters Lore (decided 2026-06-06)

- **Lookup front-door:** a web-research step (`ce-web-researcher` or a Lore-owned variant) resolves *publisher + number + reachability separately* — attributions routinely get corrected at this step. It does the finding, not the cataloguing. Do NOT catalogue its summary as the snippet — the verbatim weld capture is a separate step.
- **The record:** a `sources` row + one `passages` row whose snippet welds the number to its scope + `date_published` (the time-series spine) + a derivation/staleness flag where warranted (e.g. "derived, not measured"; "stale, Findex-2021 proxy"). For `single_draw` sources: no parity file. When `parity_file_path IS NULL`, the welded snippet IS the full context — "snippet is complete," not "context missing."
- **Heavy path stays** for `re_mined` sources (chart-dense PDF *or* dense web page): survey → figure inventory → parity transcription. That path is unchanged.

Full decision record and open items: `dev-decisions.md`. Compounded learnings: `learnings.md`. The ingest worklist (which sources, in priority order): `$LORE_HOME/ingest-todo.md`.

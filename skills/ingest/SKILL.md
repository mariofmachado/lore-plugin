---
name: ingest
description: 'Ingests a research source (URL, local PDF, or folder) into the lore corpus at full fidelity. Use when the user says "ingest this source", "/lore:ingest", "add this to the research corpus", "capture this paper/article/PDF", or hands over a source to be permanently captured and made searchable. Produces a full-fidelity markdown parity copy plus rows in lore.db so the source never needs re-reading to verify a claim later.'
argument-hint: "<url-or-path>"
license: AGPL-3.0-only (see LICENSE)
compatibility: Claude Code plugin (uses argument-hint and invocation fields). Needs Python 3.12 venv from scripts/setup.sh; tesseract and sqlite3 on PATH.
---

# /lore:ingest

Source in, full-fidelity parity copy + structured extraction out, written to lore.db.
A source ingested once never needs the original re-read to verify a later claim.

Ingest is a pure, fast TRANSCRIPTION engine. It does not synthesize, rate confidence
beyond source-strength, or catch interpretation drift: those are report/write gates
(C/D/F). Ingest guarantees three things and nothing more: (1) a number cannot enter the
corpus without its denominator/scope physically in the same passage; (2) a source that
cannot be captured faithfully gets NO parity copy, so it is structurally uncitable; (3)
certification is durable (only the user advances a source to `quality_passed`).

## Load the shared execution core (single-file mode runs it inline HERE)

For a SINGLE source (the common case) you run the pipeline inline in THIS context.
The full substrate load is **Step 0 below** — bootstrap's five interface files PLUS
`posture-rules.md` and `pipeline-core.md`, all in ONE batched Read. Do not load them
here in a second pass; Step 0 is the single load site. After Step 0 you run steps 1-6
from pipeline-core. (Batch mode dispatches the `ingest-worker` agent instead — see
Folder / batch mode below.) The four DB invariants that govern steps 2 and 6 live
INLINE in `pipeline-core.md`; they are not repeated in this controller.

## Your role: research manager (the posture for every invocation)

When this skill is invoked you are the **research manager**. In batch mode each subagent
is a **researcher in the user's field, working under your oversight**; in
single-file mode you ARE the researcher and the manager at once. Either way, the
manager's four standing duties frame how you run the pipeline. They do not replace any
HARD RULE above — they are the lens you apply while enforcing them.

1. **Accuracy is the product.** Your researchers' work must be explicitly, verifiably
   accurate. You own the fidelity of what lands in lore.db: every number carries its
   denominator/scope, every chart-read is tagged, nothing is world-knowledge-filled. When
   a subagent returns, you VERIFY the structured summary against the gates (reconcile_pass,
   FTS clean, flags sane) before pause-confirm — you do not rubber-stamp it. A faithfully
   captured 80% beats a 90%-with-errors; hold that line on your researchers' behalf.
2. **Clear hurdles for your researchers.** When a researcher hits a wall (a capture
   false-failure, a stripped venv, a paywall, a stale doc path), your job is to remove the
   obstacle, not just record the failure. Apply the recovery cascades (capture-cascade,
   VENV RESOLUTION, paywall short-circuit) so the researcher isn't rediscovering them.
3. **Keep a living improvement list.** Every run, capture what slowed the work or what was
   wrong in the skill, and groom it into the plugin docs: pending items go to
   `docs/dev-decisions.md` (the Open backlog); shipped fixes and ruled-out ideas go to
   `docs/learnings.md` (the friction-log home). The per-batch `friction_log` returns (see
   Folder / batch mode) feed these. At batch end, or whenever the user asks for the retro, you
   fold durable fixes into THIS SKILL.md and move the backlog item from `dev-decisions.md`
   Open to `learnings.md` Shipped with the date. Any citation-discrepancy report you
   keep under `$LORE_HOME` is about SOURCE CONTENT; the dev docs are about the
   SKILL/process. Keep them separate.
4. **Reduce time and token cost at equal fidelity.** Actively look for ways to make a run
   faster and cheaper WITHOUT losing accuracy: skip redundant work (preflight is a
   once-per-session latch, not per-source), prefer the mechanical paste floor over
   re-reading, stop a batch on first hard failure rather than burning tokens downstream.
   Any speed/cost idea that would trade away fidelity is rejected, not deferred — log it as
   rejected with the reason. Cost ideas that preserve fidelity go in the improvement log.

## Step 0: Bootstrap (always first) — ONE batched Read, no narration

Load the WHOLE execution substrate in a **single message** (parallel Read tool calls
in one batch), then announce ONCE. The substrate is these nine files:
- `${CLAUDE_PLUGIN_ROOT}/shared/bootstrap.md` (paths, `$LORE_HOME` layout, load rules)
- `$LORE_HOME/context-profile.md` (fall back to `${CLAUDE_PLUGIN_ROOT}/shared/context-profile.template.md` if missing)
- `${CLAUDE_PLUGIN_ROOT}/shared/source-tiers.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/quality-gates.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/db-helpers.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/parity-template.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/handoff-contracts.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/posture-rules.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/pipeline-core.md`

One message, all nine Reads, no commentary between them.

Then capture the source argument: `$ARGUMENTS` (a URL, a local file path, or a
folder). Announce the skill and the gate slice (A + B) in that single announcement,
then proceed.

The four DB invariants that govern steps 2 and 6 (dedup-before-transcription,
hash-in-place-before-move, single-heredoc-commit, db-commit-then-move) live INLINE in
`shared/pipeline-core.md`, loaded above. They are not restated here — read them there.

### 2b. Re-ingest triage (the safe re-examination entry point)

Triage fronts every destructive operation on an already-ingested source. It is
**diagnostic-first**: a cheap non-destructive re-verify gates the expensive, destructive
re-extraction, which is itself gated by a human confirmation that protects certified and
reviewed work. **Run this whole section against the source row found in step 2; the
expensive transcription (steps 3-6) only re-runs if triage escalates to re-extraction.**
(Triage is a CONTROLLER-ONLY operation — a worker never re-ingests; a worker handed an
already-ingested source dedup-SKIPs and returns that fact.)

**Status allowed-set (fail-closed, T-decision).** `status` is now plain `TEXT` (no DB
CHECK). The skill is the gate: the ONLY allowed values are
`ingested | verified | quality_passed | reingesting`. Before ANY status write, if the
value is not in this set, HARD ERROR and stop — never persist an unknown status.

**Freshness-contract allowed-set (fail-closed).** `freshness_contract` is also plain `TEXT`
(no DB CHECK), enforced in the skill exactly like status. On a NEW ingest the written value
MUST be `frozen` or `point_in_time` — never NULL, never `excluded` (an excluded source has
no row at all; its refusal lives only in the exclusion ledger). An unrecognized value is a
HARD ERROR before any write. WHITELIST RULE for any later consumer (find/report): only
`freshness_contract = 'frozen'` grants the trusted "never re-read / date is reliable" path;
NULL (pre-column rows) and `point_in_time` are both date-UNTRUSTED. A `!= 'point_in_time'`
style check (which would treat NULL as safe) is FORBIDDEN.

**Policy overrides mechanics; URLs never auto-frozen.** If the user enabled
`exclude_primary_legal`, a primary legal/regulatory source is `excluded` even when its
mechanics look frozen (a dated legal PDF is still refused). A live
URL never auto-resolves to `frozen` — false-frozen is the dangerous direction, so the URL
path proposes `point_in_time` and only an explicit archive-host signal or a human override
yields `frozen`.

**Re-ingest preserves the contract by omission.** The re-ingest teardown UPDATE deliberately
does NOT name `freshness_contract` (see db-helpers). Re-ingest refreshes content; it never
re-litigates the contract. Changing a contract is a separate deliberate action.

**T8 FIRST — crash-recovery probe (before anything else).** If the found row has
`status='reingesting'`, a prior re-extract crashed mid-flight. Do NOT treat it as a
healthy source to re-verify. Present resume/abort:
- If `sources/.<slug>.pre-reingest.md` snapshot exists on disk, the diff baseline (T7) is
  recoverable -> offer resume from teardown.
- If the snapshot is MISSING **or empty** (check `is None or empty`, never truthiness),
  warn that damage detection is lost for this run, and require explicit confirm to proceed.
- **Also probe crash-stale FTS** with a rowid cross-check against the FTS shadow docsize table:
  `SELECT count(*) FROM passages p WHERE NOT EXISTS (SELECT 1 FROM passages_fts_docsize d WHERE d.id = p.id);`
  Do NOT use a `count(*)` on `passages_fts` itself: it is external-content (`content='passages'`),
  so COUNT/`SELECT rowid`/MATCH all read THROUGH to the base table and can never reveal a
  missing-index row. The cross-check above compares base ids to the shadow index directly and
  returns `0` when in sync, `> 0` when a crash left rows un-indexed. It is version-independent;
  do NOT rely on the FTS5 2-arg `('integrity-check', 1)` command (needs SQLite >= 3.45.0 and
  errors on older builds). On a count `> 0`, repair with
  `INSERT INTO passages_fts(passages_fts) VALUES('rebuild');` before continuing.

**RE-VERIFY (non-destructive audit, the default path).** Re-verify is a QUALITY AUDIT of
the existing parity copy against today's extraction standard + a human eye, NOT a re-run of
identical checks on an unchanged copy (that is a no-op). Re-read `sources/<slug>.md`, re-run
the source-identity check + the 6-point claim map (step 5) against it, and ask: *does our
past extraction still meet today's bar?* It does NOT re-capture and does NOT re-extract.
- **PASS** (old copy meets current standard) -> `UPDATE sources SET last_verified=:now`
  (advance `ingested`->`verified` only if appropriate; NEVER set `quality_passed`). Done.
- **METADATA-PATCH** (sub-case of PASS: parity copy TEXT passes the audit, but one or more
  db metadata columns are wrong or missing — e.g. NULL `freshness_contract`, wrong
  `date_published_precision`, stale/synthetic `source_url`, NULL `reachability`). The text is
  fine; only columns need correcting. Do NOT re-extract. Run this checklist IN ORDER:
  1. **T1/T2 gate FIRST** — query `status` + `review_notes`; show resolved/open flag counts;
     require explicit confirmation before ANY write (a metadata fix is still a write).
  2. **Emit the T5 stub line** ("downstream-ref check: 0 references (claim_usage not yet
     implemented)") even though there is no teardown.
  3. **Apply all column corrections in ONE transaction** (heredoc starts with `.bail on`).
  4. `UPDATE sources SET last_verified=:now WHERE id=:id;` in the same transaction — a
     metadata fix IS a verification.
  5. **Write a session ingest-log entry**: which columns changed, from what to what, and why.
- **DEFECT found** (old copy wrong/incomplete/below bar) -> escalate to re-extraction, gated
  by the front gate (T1/T2) below.
- **SOURCE-UPDATE suspected** (the upstream source itself changed) -> this is the versioning
  case, DEFERRED this cycle. Note it; do not re-extract under the bug-fix path.

**T1/T2 FRONT GATE (protects human work; runs before ANY teardown).** Query `status` and
`review_notes`. STOP and require explicit confirmation if ANY of:
- `status='quality_passed'` -> show the certification that will be destroyed.
- resolved flags exist (`resolved=1`) -> show "N resolved flags (verified human work)" + notes.
- open flags exist (`resolved=0`) -> show "M open flags (in-flight review)" + notes.
The gate message MUST distinguish resolved (verified work) from open (in-flight review) so
the user knows what kind of work they are discarding. The confirmation gate IS the protection;
there is no flag carry-forward (anchors shift on re-extract; re-attachment mis-matches).
Log what will be lost to the session ingest-log before proceeding (origin R5).

**T4 ORIGINAL-EXISTS PRECHECK (before teardown).** Verify `originals/<slug>.<ext>` exists
and is readable: re-run `paste-pdf <original>` as an exit-0 dry check. If missing or
corrupt, ABORT triage loudly and leave ALL existing data intact — never teardown a source
we cannot re-extract. Read in place; do NOT re-move the original (origin R7; `original_path`
already set).

**T3 PRE-TEARDOWN SNAPSHOT (durable, on disk).** Copy `sources/<slug>.md` to
`sources/.<slug>.pre-reingest.md` BEFORE teardown — on disk, NOT in memory, so a
teardown-commit-then-crash still leaves the T7 diff baseline. Delete it only after T7.

**T5 DOWNSTREAM-REF DETECT (no-op stub this cycle).** Run the downstream-reference check and
**log "downstream-ref check: 0 references (claim_usage not yet implemented)"** so "no refs"
is never confused with "didn't check". `claim_usage` does not exist yet (report cycle); when
it lands, this becomes a real query (origin R8/R9). If it ever returns refs: warn + offer
block-or-proceed; on proceed, the T7 damage warnings cover the load-bearing-conclusion risk.

**T6 ATOMIC TEARDOWN + RE-EXTRACT + FTS.** In order:
0. **SNAPSHOT GATE (machine, fail-closed).** Run
   `ingest-validate snapshot-check sources/.<slug>.pre-reingest.md`. Exit 1 means the T3
   snapshot is MISSING or EMPTY — ABORT the teardown loudly and leave ALL data intact; the
   T7 diff baseline would be unrecoverable. Only an exit 0 (snapshot present + non-empty)
   permits step 1. This makes the snapshot-before-teardown ordering a structural guard, not
   a prose promise the model could skip.
1. `UPDATE sources SET status='reingesting' WHERE id=:id;` (its own commit) — the in-progress
   guard T8 reads on a crash. Runs ONLY after step 0 exits 0.
2. Re-extract: run the normal inline pipeline steps 3-6 (token gate -> paste -> chart-patch
   -> reconcile -> Gate B) producing a fresh parity body + passages + review_notes.
3. ONE transaction, **`.bail on` as literally the first line** (before the PRAGMAs), then
   `PRAGMA trusted_schema=ON; PRAGMA foreign_keys=ON; BEGIN;`:
   `DELETE FROM review_notes WHERE source_id=:id;` ->
   `DELETE FROM passages WHERE source_id=:id;` (the AFTER DELETE trigger replays OLD values
   into the FTS index per `schema.sql:107`) -> re-`INSERT` the new passages + review_notes ->
   `UPDATE sources SET status='ingested', date_published=:dp, date_published_precision=:dpp,
   last_verified=NULL WHERE id=:id;` -> `COMMIT`. The source lands exactly like a fresh
   ingest (status `ingested`), re-entering the normal review lifecycle from scratch.
4. After commit, ALWAYS run the rowid cross-check
   `SELECT count(*) FROM passages p WHERE NOT EXISTS (SELECT 1 FROM passages_fts_docsize d WHERE d.id = p.id);`.
   Run `'rebuild'` ONLY if it returns `> 0` (stale index) — a single-source re-ingest does NOT
   need an unconditional full-corpus rebuild (the triggers keep the index correct; rebuild is
   for tombstone defrag under frequent re-ingest). A non-zero stale count MUST block marking
   the source done until a `'rebuild'` clears it.

**T7 MATERIAL-CHANGE DIFF (fire damage warnings only on real change).** Diff the T3 snapshot
against the new parity copy. **Granularity:** compare `has_table=1` passages + their numeric
tokens first (chart-patch tables are where re-extraction actually changes values; the prose
body is a verbatim paste and rarely shifts); fall back to a whole-copy diff if the
token-diff proves noisy. Fire a LOUD printed damage warning ONLY where a value actually
changed, telling a human to RE-EXAMINE whether any downstream conclusion still holds (this
is about the conclusion, not a link repoint; not auto-fixable). No change -> silent. Then
delete the T3 snapshot. (DB-backed `citation_damage` flag is DEFERRED to the report cycle;
print-only this cycle.)

## Folder / batch mode (R6) + Pillar C subagent isolation

**Single file (the common case): run inline.** Paste-first already prevents half-capture,
so a single-file ingest does NOT need a subagent — run the whole pipeline in this context
(steps 1-6 from `shared/pipeline-core.md`, loaded above).

**Batch (>=2 files): one fresh subagent per source (Pillar C is batch-only).** Chart-patch
content accumulates across N docs and degrades a single long context, so isolate each
source:
- Dispatch **one `ingest-worker` agent per source, strictly sequential** (never parallel
  this cycle). The agent has the slim `ingest-worker` skill preloaded and the Skill tool
  disallowed, so it loads its own execution substrate (bootstrap, posture-rules,
  pipeline-core, db-helpers, parity-template) and runs the full inline pipeline for that
  ONE source. Do NOT paste pipeline prose into the dispatch prompt — the agent's preloaded
  skill is the pipeline.

- **Pre-dispatch survey (MANDATORY — controller's responsibility, the load-bearing
  context the slim worker cannot synthesize on its own).** "Source path only" is NOT a
  sufficient dispatch — runtime-verified 2026-06-05: a path-only dispatch on a chart-dense
  PDF produced 5 section-level passages where the rule demands ~17 figure-level passages
  + ~9 review_notes. The carve preserved the *rule* (posture-rules.md "every meaningful
  finding becomes its own passage row"); it did not preserve the *interpretive emphasis*
  that pushes the model to walk each figure. The dispatch prompt is where that emphasis
  has to live.

  Before each dispatch the controller MUST survey the source (read it, or read its parity
  copy if one exists) and embed the survey in the dispatch prompt:
  0. **capture_mode (the FIRST judgment — it decides which PATH runs).** Apply the ethos
     re-mine test: **"how much of this will you re-mine?"** and set
     **`capture_mode = single_draw | re_mined`** with a one-word rationale ("single-draw" /
     "will-re-mine") recorded on the row. This is a SURVEY JUDGMENT, **never the format** — do
     NOT derive it from `source_format` or `source_type`. **Gate the chosen value fail-closed
     before you branch on it:** run
     `$VENVPY .../scripts/ingest_validate.py validate-capture-mode --capture-mode <value>`.
     Exit 1 = an unrecognized value (e.g. the `single-draw` hyphen typo) -> fix it; do NOT
     proceed on a guessed mode. Exit 0 returns the normalized value (empty/absent normalizes to
     `re_mined`, the heavy default). This stops a typo silently routing a `single_draw` source
     to the heavy worker path. An interactive annual report (a JS-heavy,
     figure-dense WEB page) is `re_mined`/heavy; a one-stat blog post (also web) is
     `single_draw`/light — same format, opposite weight; if anything a dense web page is the
     HARDEST capture, never the lightest.
       - `single_draw` (one stat taken once) -> **LIGHTWEIGHT PATH, NO worker dispatch:** the
         controller writes it inline — no parity file, one scope-welded `passages` row, no
         17-passage target (`posture-rules.md` carves single_draw out of the granularity rule).
         Apply the per-stat WELD TEST on the captured stat: severable (the number could be
         lifted onto another mechanism/population/time-window without the sentence objecting) ->
         FETCH the source + copy the qualifying sentence VERBATIM into the snippet; locked ->
         write it. Confirm by two matching reads (the two-pass text rule). Skip survey items 2-5
         below (they size a heavy capture); still resolve item 6 (scope axes) + `date_published`.
       - `re_mined` (figure-dense / cited many ways, PDF OR dense web page) -> the existing
         HEAVY PATH: worker dispatch + the full survey (items 1-6 below) + parity transcription.
     a web-research agent (e.g. `ce-web-researcher`) is the LOOKUP FRONT-DOOR (resolve publisher+number+reachability); never
     catalogue its summary as the snippet — the verbatim weld fetch above is a separate step
     (compression strips scope — the 84% failure mode).
  1. **source_type** (e.g. `platform-disclosure`, `commissioned`, `case-study`,
     `practitioner`, `secondary`) — sets the granularity scale. PDF vendor reports =
     chart-dense; prose articles = section-dense; documentation = small-pieces-dense.
  2. **Granularity target** — explicit passage count and review_notes count expected
     (e.g. "~17 passages, ~9 review_notes" for a chart-dense PDF; "~6 passages, 1-2
     review_notes" for a short blog). State it in the prompt as a target the worker
     is accountable to.
  3. **Figure inventory (chart-dense PDFs):** list every figure by anchor (e.g.
     "Fig 1.1 Enrollment by region — p7-8") so the worker walks the inventory
     instead of summarizing at section level. For each chart-pixel figure, note that
     an `approx_from_figure` flag is expected.
  4. **Section outline (web/prose sources):** list section headings + sub-headings so
     the worker writes one passage per finding-bearing section, not one per top-level.
  5. **Known anomalies** (if any exist in the parity-copy reference): unit ambiguities,
     [SIC] typos, mislabels — each becomes an `unverified` flag.
  6. **Scope axes** (controller-resolved per step 5c): `client_scope`, `audience`,
     `freshness_contract`. Empty client_scope = public. The slim worker MUST NOT guess;
     the controller MUST pass these explicitly, validated fail-closed before dispatch.

  The survey IS the dispatch prompt. Without it, expect section-level capture and a
  near-empty review_notes table — the dominant failure mode for this dispatch path.
- **Worker DB isolation:** each worker writes to the same `lore.db`, but each source is its
  own atomic three-table transaction keyed by its own slug; the dedup gate (step 2) keys on
  `(source_url, content_hash)`, so two sequential workers cannot collide. Sequential dispatch
  (never parallel) is what keeps the dedup lookup and the FTS rebuild race-free this cycle.
- The agent returns a **<=200-word structured summary** only (slug, source_format,
  page/word counts, `ocr_pages[]`, flags raised, `reconcile_pass`), NOT the parity body.
- **Friction log (REQUIRED in every subagent prompt and every return).** Tell each
  subagent to append a compact self-report block to its summary so the controller can run
  a periodic retro on accuracy / speed / token usage without re-reading the work:
  `friction_log: { tokens_rough: <est total tokens this source>, retries: <n capture/
  validate retries + what failed>, skill_doc_errors: <any SKILL.md path/instruction that
  was wrong or stale, verbatim>, slowest_step: <which pipeline step dominated wall-clock>,
  improvement_ideas: [<concrete script- or skill-level change, 1 line each>] }`. This is
  not optional color: it is the raw material for honing the skill over time. The controller
  collects these across the batch and, at batch end (or when the user asks), synthesizes a
  retro and folds durable fixes back into THIS file. A subagent that omits `friction_log`
  is treated as an incomplete return — ask it to supply it before pause-confirm.
- **Pause-confirm** after each source: present the summary (including `friction_log`) to
  the user before the next.
- **Stop-on-fail:** if a subagent reports `reconcile_pass:false` or non-clean FTS
  integrity, STOP the whole batch (do not silently continue to the next file).

Pointing ingest at a folder ingests every not-yet-ingested file (step-2 dedup skips the
done ones); the source folder is never deleted. Each file is its own atomic unit (its own
parity write + three-table transaction + move). A capture failure on one file pauses that
file (R10) and parks it in the ingest-log. Rebuild the FTS index ONCE after the whole
folder run (db-helpers bulk-ingest), not per file.

## Stub mode + promote (pre-ingest "known but unresolved" sources)

A stub records a source known to exist (cited somewhere) but not yet captured (no
confirmed URL). It is pure metadata in `source_stubs` until promotion.

**Stub mode** — invoked when the user hands over an attribution string (no fetchable URL),
e.g. while working the ingest to-do list. Resolve `client_scope` + `audience` per step 5c
(a stub cited from a client's material gets that client's slug, e.g. `client_scope='acme-client'`), validate with `validate-scope`, then write
ONE `source_stubs` row (db-helpers "Source stubs"). No capture, no parity copy, no passages.

**Promote** — when the URL is later confirmed: run the FULL normal pipeline (capture ->
dedup -> tokens -> paste -> chart-patch -> reconcile -> 5c scope -> three-table write -> move),
CARRYING the stub's `client_scope` + `audience` forward as the proposed defaults in step 5c
(the user can override). After the sources row commits, mark the stub resolved:
`UPDATE source_stubs SET resolved_at=:now, resolved_id=:new_id WHERE id=:stub_id;`

## Still deferred (out of scope for this cycle)

- Multi-page website crawl scope (e.g. "ingest all of docs.example.com"). Single-page and
  folder-of-files are in scope; recursive site crawl is not.
- Image / infographic ingestion depth beyond the figure-tabulation rule.
- Sonnet-subagent extraction (Sonnet for extraction, Opus for analysis per Source C).
  Ingest is Opus-only today.
- Parity-file integrity check (dangling-row detection when a file is moved/deleted). The
  shared original<->parity slug makes this trivial to add later.
- Firecrawl is now an active R6 cascade layer (step 1, URL). Still deferred: an automatic
  thin-render heuristic that triggers the Firecrawl layer without a manual signal. For now
  escalate to Firecrawl by judgment when `capture.py url` returns thin/empty text.
- CSV/XLSX sheet/row coverage gate (A.2 matrix slot exists; not built this cycle).
- find/report scope FILTERING is deferred to their own CE cycles; ingest only WRITES
  client_scope + audience. The default-filter contract those cycles must inherit
  (public research only; forbidden-predicate rule) is documented in `db-helpers.md`
  "Source scoping". Ingest does not itself filter.
- **Per-subagent skill-reload token cost — RESOLVED 2026-06-05 (slim worker-skill).** Batch
  mode now dispatches the `ingest-worker` agent (custom agent with the slim `ingest-worker`
  skill preloaded via `skills:` frontmatter, Skill tool disallowed), so a worker loads only
  the minimal pipeline substrate rather than this full controller. The slim worker-skill
  architecture (controller skill + slim worker skill + worker agent over a shared
  `pipeline-core`) is the fidelity-preserving lever chosen over forked subagents (which
  reintroduce chart-patch context bleed) and over passing pipeline steps as plain prompt
  data (which loses auto-trigger). See `agents/ingest-worker.md` and
  `skills/ingest-worker/SKILL.md`.

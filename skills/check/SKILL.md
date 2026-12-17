---
name: check
description: 'Verifies every claim in a draft or published artifact against the lore corpus, hunts sources for unresolved claims, and surfaces what the corpus already holds on a topic before drafting. Use when the user says "check this draft", "/lore:check", "fact-check this against lore", "verify the citations", "what do we have on X", or before any outward-facing content or client deliverable ships. Fail-closed: a number with no passage behind it is a hard stop, never a warning. Produces a verdict ledger, ingest-queue entries, and a needs-a-human escalation list.'
argument-hint: "<artifact-path-or-topic>"
license: AGPL-3.0-only (see LICENSE)
compatibility: Claude Code plugin (uses argument-hint and invocation fields). Needs Python 3.12 venv from scripts/setup.sh; tesseract and sqlite3 on PATH.
---

# /lore:check

Two modes, one retrieval engine. **LOOKUP** surfaces what the corpus already holds
on a topic (run BEFORE drafting, so the draft starts from welded claims instead of
memory). **VERIFY** enumerates every claim in an artifact and fail-closes on any
that does not resolve to a welded passage (run before anything ships, and on
already-published artifacts as the reverse audit — forward and reverse are the same
operation).

**check ORIENTS and ENFORCES; it never produces.** It does not draft, does not edit
the artifact, does not run voice. The test for any future addition to this skill:
does it read and verdict, or does it generate? Generation belongs in conversation
plus your voice and copy-editing passes, never here.

**Failures this skill exists to prevent:** a figure lifted onto a different mechanism (the
84% case: a Smart Retry rate cited for SSO), a range whose upper bound has no source, a
benchmark misquoted from memory, and one source's number credited to another. All are the
same class: a claim that reads as sourced but has no faithful passage behind it.

## Step 0: Bootstrap (always first)

Load the interface layer in ONE batched Read (parallel calls, no commentary between):
- `${CLAUDE_PLUGIN_ROOT}/shared/bootstrap.md` (paths, `$LORE_HOME` layout, load rules)
- `$LORE_HOME/context-profile.md` (`$LORE_HOME` is `~/lore` when unset; fall back to `${CLAUDE_PLUGIN_ROOT}/shared/context-profile.template.md` if missing)
- `${CLAUDE_PLUGIN_ROOT}/shared/source-tiers.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/quality-gates.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/db-helpers.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/parity-template.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/handoff-contracts.md`

Capture the input: `$ARGUMENTS`.

**Mode select:** a path to a file (draft `.md`/`.mdx`, deliverable text, published
post) → VERIFY. A topic or question → LOOKUP. Ambiguous → ask.

**Gates this skill runs (its slices of `shared/quality-gates.md`):** Gate C
(whole-document read, VERIFY Phase 1), Gate E (may advance `ingested` → `verified`
after re-grounding; NEVER sets `quality_passed` — the user only), Gate F (IP-protection
+ claims-trace + house style, on outward-facing artifacts), and the inference rule.

## LOOKUP mode (corpus-first, before drafting)

1. **Scope the corpus.** DEFAULT = the public allowlist:
   `(client_scope IS NULL OR client_scope = 'industry-research') AND (audience IS
   NULL OR audience IN ('research', 'marketing'))`. `industry-research` is the
   corpus's PUBLIC/shared scope (most secondary sources found during client work
   belong here; only genuinely confidential client material, a slug listed in
   `$LORE_HOME/config.json`, is restricted), so it belongs in the public default. `marketing` is the audience tag
   for vendor/practitioner posts, which are legitimate published citations. A context
   that explicitly names a client slug widens client_scope to
   `(client_scope IS NULL OR client_scope IN ('industry-research', :slug))`. NEVER
   use `!=` predicates (forbidden-predicate rule) — the allowlist keeps every
   confidential slug out by default. There is no cross-client mode.
2. **Search.** FTS per the db-helpers Search pattern, 2-4 query variants (the
   tokenizer is porter-stemmed; try synonyms and the domain's own vocabulary).
   Introspect-first rule applies: `PRAGMA table_info(...)` before any SELECT.
3. **Read what the search points to.** `parity_file_path IS NULL` → the welded
   snippet IS the full context (read NULL as "snippet complete," never "context
   missing"). Otherwise OPEN the parity copy and read the located section — the
   snippet is a lure to the right page, not the evidence.
4. **Present welded claims**, each with: source name, `date_published` (+ precision
   — `ingestion_fallback` is date-UNKNOWN, never "recent"), `status`, and any flags
   (`disputed`, derivation, staleness, `point_in_time`). A `[DISPUTED]` weld is
   presented WITH its dispute. An attribution-welded client-internal claim ("per
   <client>'s internal roadmap") is presented as client belief, never market fact.
5. **Name what the corpus is SILENT on.** The gap list is the draft's ingest
   shopping list — absence surfaced explicitly, never papered over (Source C
   mistake #8).

LOOKUP writes no artifacts; results live in the conversation. The draft that
follows is itself verified by VERIFY, so nothing is lost by not persisting the
lookup (the boundary rule wins over the convenience).

## VERIFY mode

### Phase 1 — whole-artifact read (Gate C slice)

Read the ENTIRE artifact top to bottom in this session — no skimming to the cited
bits. Enumerate every tier/threshold/range definition in the artifact as a written
list (Gate C's structural tier audit). Classify the artifact's destination
(outward vs internal) and RECORD it in the ledger header (`destination:`) — it
decides whether the Gate F slice runs in Phase 7, and the validator enforces the
pairing (an outward ledger without `gate_f_run: yes` is malformed).

### Phase 2 — claim enumeration

Walk the artifact and number every checkable claim `C1..Cn`:

- **QUANT** — number, percentage, range, count, currency amount, multiple.
- **ATTRIBUTED** — a named study/source/person makes a claim ("X found that..."),
  with or without a number. Author names and titles are claims too (the
  Costes/Bonnaire error was an ATTRIBUTED defect, not a QUANT one).
- **MECHANISM** — a citation for a mechanism or direction with deliberately no
  number (the Lally/Ariely pattern). Verify direction and source identity; never
  let a number creep in at resolution time.
- **INFERENCE** — `[INFERENCE]`-tagged or clearly inferential bridge claims.

Claim count is an output of the artifact, never a target. For each claim, run the
severability lens (the ethos weld test): write down the scope the claim DEPENDS on
— denominator, population, geography, as-of date, measurement setting, attribution
owner. That scope list is what resolution must match in Phase 3.

**Verbatim-claim rule (the upstream guard).** The ledger's `claim:` field MUST be
copied character-for-character from the artifact, INCLUDING the source/attribution line
when the attribution is part of the claim (a stat and its "Source:" line are one claim).
Never summarize, compress two source lines into one, or paraphrase the attribution from
what a search returned — re-read the exact artifact lines and transcribe them. WHY this
is a gate, not a nicety: a `claim:` field that compresses "Vendor A (2022);
Vendor B (2025)" into "(Vendor B)" manufactures a misattribution that does not exist in the doc and drives a
wrong verdict downstream. Transcription puts the real attribution physically in front of
you, where a misread is harder. The Phase 6 DEFECT re-read rule is the SAME discipline
applied to the `Current:` block; both exist because verdicts written from search memory
instead of doc text are the founding failure class.

### Phase 3 — resolution against the corpus

Per claim: FTS search under the allowlist scope. The predicate appears here
VERBATIM because VERIFY is the highest-risk call site — never re-derive it from
memory:

    -- DEFAULT (no client named in this run):
    WHERE (client_scope IS NULL OR client_scope = 'industry-research')
      AND (audience IS NULL OR audience IN ('research', 'marketing'))
    -- Explicit client context only:
    WHERE (client_scope IS NULL OR client_scope IN ('industry-research', :slug))
      AND (audience IS NULL OR audience IN ('research', 'marketing'))

`industry-research` is the corpus PUBLIC/shared scope;
`marketing` is the audience tag for vendor/practitioner posts. Both belong in the
public default — only genuinely confidential client material (slugs in `config.json`)
is restricted. NEVER use `!=` predicates (db-helpers forbidden-predicate rule); the
allowlist keeps confidential slugs out by default. There is no cross-client mode.

**Mixed-scope procedure (two-pass):** resolve ALL claims at DEFAULT public scope
first. Only if claims remain UNRESOLVED and the run context legitimately names a
client, re-run just the UNRESOLVED subset at client scope. Record in each claim's
`note` which scope resolved it; the header `corpus_scope` reflects the widest
scope used, and the ledger notes which claim ids required client scope. This keeps
public claims cleanly public (the whole ledger is not tainted confidential for two
client-resolved claims) and prevents false UNRESOLVEDs. Verdicts:

- **RESOLVED** — a passage carries the figure WITH matching scope. Record source id
  + passage id + a one-line scope-match note. Proceeds to Phase 4 re-grounding
  before it counts.
- **SCOPE-MISMATCH** — the number exists in the corpus but the artifact uses it
  with a different denominator / population / geography / time window / channel.
  This is a defect in the ARTIFACT. Record both scopes verbatim.
- **DISPUTED** — resolves to a `[DISPUTED]`-welded passage. The artifact may not
  cite the disputed figure as fact; it may cite the dispute itself.
- **ATTRIBUTED-ONLY** — resolves only to an attribution-welded client-internal
  passage. Usable solely in "per <client>" framing; as a market fact it is
  UNRESOLVED.
- **UNRESOLVED** — no passage. Goes to Phase 5 (source hunt).

MECHANISM claims resolve to source existence (a `sources` row or a `source_stubs`
row) plus a direction check against the snippet/parity. INFERENCE claims must trace
to at least one passage (the inference rule); an inference tracing to nothing is
UNRESOLVED.

### Phase 4 — re-grounding (the live second fact-check)

For every RESOLVED claim, before the verdict counts:

- **Frozen source / `original_path` present** → the parity copy IS the re-read
  surface. Re-read the located parity section (not session memory, not the db
  snippet).
- **Live URL** (especially `freshness_contract = point_in_time`) → re-fetch the
  live page and confirm the figure + scope are still present. Page drifted, figure
  gone, or URL rotted → downgrade to UNRESOLVED with a note (the lead-store
  premise: the row informs the cite; it is not the cite).
- **`status = 'quality_passed'`** → Gate E trust exception: no re-verification
  needed; record `regrounded: quality_passed (trust exception)`.

**Legal currency (every run, no exceptions).** Matching the text is not enough for law. Run
`$VENVPY ${CLAUDE_PLUGIN_ROOT}/skills/ingest/scripts/legal_status.py check --source-ids <ids>`
over every source a RESOLVED claim rests on (`$VENVPY` = `${LORE_VENV:-~/.local/share/lore/venv}/bin/python`).
It ignores non-legal sources. `quality_passed` does NOT exempt a source. Per verdict:
- `outdated` (exit 1) → if the draft states it as current law, the claim is UNRESOLVED with a
  DEFECT: give the corrected text. If the draft presents it as history or says it was replaced,
  it stands; say so in the note.
- `stale` or `unchecked` → look the status up on a live page now and record it with
  `legal_status.py set` (pipeline-core "Legal sources" has the statuses), then re-run. If you
  can't confirm it, the claim may stand, but warn the user: "not confirmed as current law".
- `pending` → the draft must not present it as settled. Warn, with what is pending.
- `current` → no action.
Put each verdict in the claim's `note`, and list every warning in the closing summary. In LOOKUP
mode, run the same check and show the verdict beside each legal source.

After a successful re-ground, check MAY advance that source `ingested` →
`verified` (db-helpers status pattern). NEVER `quality_passed`. Before advancing,
confirm the source's `client_scope` is in this run's resolved scope (NULL /
`industry-research` always; a client slug only when this run named it); otherwise
skip the advance and note it in the ledger.

### Phase 5 — source hunt (UNRESOLVED claims only)

Hunt under the tier lens (`shared/source-tiers.md` plus the standing sources in `$LORE_HOME/context-profile.md`): when more
than one candidate source could back the claim, prefer T1/T2 over T3, recency and
methodology per the profile. Cascade, each rung recorded in the ledger note as
tried:

1. **Claim names a URL or source** → fetch it (WebFetch; if blocked, the
   reader(s) in `web_fallback`, `$LORE_HOME/config.json`; if unset, ask the user). Firecrawl retrieves rendered page TEXT — it does NOT retrieve a
   Cloudflare/session-gated PDF binary (it returns the HTML page instead).
2. **Scholarly** → resolve the DOI (title + authors must match, not just the
   journal — Gate B's DOI rule), then hunt green OA: preprint servers (SSRN,
   arXiv), institutional repositories, author pages. A preprint substitutes ONLY
   with the version difference noted in the ledger and, on ingest, welded into the
   record. Before trusting any captured academic PDF as full text, confirm the
   RESULTS payload is physically present (grep for the β/t/p/table payload) — a
   publisher "section snippets" preview passes a clean paste while every body
   section truncates mid-sentence ("Purchase PDF", "section snippets",
   "Organizational access" are the tells).
3. **Gated** (Cloudflare-blocked binary, login wall, purchase wall) → ESCALATE.
   Manual fetch is the documented cascade floor; the user can often pull what
   automation cannot. Do not grind extra automated rounds first.
   If the user can't get it either, mark the claim's source NOT AVAILABLE TO LORE in the ledger
   note and the closing summary. The claim stays unverified: it is not evidence against it.
4. **Nothing findable** → stub (`source_stubs`, db-helpers pattern, when
   author/title are known) or drop. A stub written during a client-scoped run
   carries that `client_scope` on the `source_stubs` row — a source that exists
   only to back a client-doc claim is itself client-scoped.

### Phase 6 — dispositions + artifacts

Every claim not RESOLVED or already DROPPED gets exactly ONE disposition:

- **ingest-now** — load-bearing for this artifact AND the source is in hand.
  Pause, get the user's approval, then invoke `/lore:ingest` for it (the one automated
  handoff). When the run is client-scoped, pass the scope explicitly to ingest
  ("ingest this source; client_scope = <slug>") and confirm the scope landed
  before the write commits — a scope dropped at this handoff lands the source as
  public. When the ingest completes, re-run Phase 3 for that claim.
- **queue** — valuable but not blocking: append to the "From lore:check" section of
  `$LORE_HOME/ingest-todo.md`, and/or write a
  `source_stubs` row when author/title are known without a confirmed URL.
- **escalate** — needs the user's hand on something the queue cannot express: a typed
  entry in `escalation.md`. Only two types belong here — DEFECT (a SCOPE-MISMATCH or
  DISPUTED factual error in the artifact, with exact corrected text) and PULL (a gated
  source automation could not fetch, rung 3 above). Source CAPTURE is never an
  escalation — an ingest-now or queue source goes to `ingest-todo.md`, not here (see
  the escalation format below). **Before writing any DEFECT entry, re-read the
  artifact's exact lines and quote them VERBATIM in the `Current:` block.** A defect is
  a wrong sentence in the user's doc; its evidence is the doc itself, never the ledger note
  or session memory (which can drift from the text — this is the rule that catches a
  mis-stated defect before it reaches the user). **Reconciliation rule:** the ledger block
  and the escalation entry for the same claim are ONE finding in two places — if
  re-reading the doc while writing the escalation changes your understanding of the
  claim (e.g. the re-read proves the doc's attribution was correct, so the
  ledger's "misattributed" note was wrong), go back and correct the ledger block
  in the same pass. Never leave the two artifacts telling different stories about one
  claim. The ledger is the certified record; an escalation that contradicts it means one
  of them is wrong, and silence is not a resolution.
- **drop** — the claim/number comes out of the artifact. check records the
  disposition; the actual edit happens in conversation, not by check. A drop never
  makes THIS ledger publishable: the final PASS comes from re-running VERIFY on
  the edited artifact, where the dropped claim no longer enumerates.

**Artifacts** (persistent state lives under `$LORE_HOME`, never in the plugin):
`$LORE_HOME/checks/<YYYY-MM-DD>--<artifact-slug>/`

- `ledger.md` — the verdict ledger (format below). For LinkedIn/short-form
  artifacts the ledger IS the citation sidecar: the surface text stays clean of
  inline citations; the ledger carries the traces.
- `escalation.md` — the needs-a-human list (format below).

**Client-scope handling:** when `corpus_scope` names a client slug, prepend to
BOTH artifacts: `> CONFIDENTIAL — contains claims from client-scoped sources
(client: <slug>). Surface only in contexts that name this client.` and name the
scope in the commit message so the repo history carries the classification.

### Phase 7 — the fail-closed gate

Run:
`python3 ${CLAUDE_PLUGIN_ROOT}/skills/check/scripts/check_validate.py ledger <ledger-path>`

- Exit 0 → publishable: every claim RESOLVED, and the artifact's sha256 still
  matches the ledger's `artifact_sha256` (the validator recomputes it; a PASS over
  text that changed since the run is a STALE PASS and exits 2).
- Exit 1 → **HARD STOP.** The artifact may not ship. Print the open claims —
  DROPPED blocks count as open, because the dropped number is still physically in
  the text until the artifact is edited and re-verified. Never world-knowledge-fill
  a number, never soften the stop to a warning.
- Exit 2 → the ledger is malformed or stale; fix and re-run.

**Honest limitation (state it, never over-claim):** the validator certifies the
LEDGER, not the artifact. Claim enumeration (Phase 2) is model judgment — a claim
the read missed never enters the ledger, so exit 0 covers the enumerated claims
only. The whole-artifact read in Phase 1 is the sole defense against a missed
claim; that is why it is a gate, not a preamble.

For outward-facing artifacts, also run the rest of the Gate F slice: the
IP-protection test (the operator's IP boundary in `context-profile.md`) and any house style it lists. After completing it, set
`gate_f_run: yes` in the ledger header — the validator rejects a
`destination: outward` ledger without it, so a skipped or destination-misclassified
Gate F is structurally malformed, not silently absent. The claims-trace third of
Gate F is this skill's whole job — the validator is its enforcement.

**Re-run rule:** VERIFY runs after the LAST text mutation. A voice pass
(voice or copy-editing passes) can sever a welded scope or drop a qualifier ("up to"
becoming an average); any edit after a PASS invalidates the PASS — the sha256
guard makes this mechanical, not honor-system. **Delta re-verify:** on a re-run, a
claim whose verbatim text and surrounding qualifier context are unchanged from the
prior ledger carries its RESOLVED verdict forward (re-ground only `point_in_time`
live URLs older than the prior run); full Phase 3-4 applies only to new or edited
claims. Without this, the re-run costs as much as the first run and becomes the
most-skipped step.

### Phase 8 — report

BLUF summary to the user: PASS or HARD-STOP; claim count; verdict counts by type;
queue entries written; escalations awaiting them. Artifact fixes (corrections,
drops) happen in conversation after the report; then re-run VERIFY per the re-run
rule.

## Ledger format (`ledger.md`)

Header fields, then one block per claim. The validator enforces this shape.

    artifact: <absolute path>
    artifact_sha256: <sha256 of the artifact file when the ledger was written>
    date: <YYYY-MM-DD>
    mode: verify
    corpus_scope: public+research [| public+research+client:<slug>]
    destination: outward | internal
    gate_f_run: yes | n/a   (must be "yes" when destination is outward)
    status: OPEN | PASS | HARD-STOP

    ## C1
    claim: "<the claim verbatim as it appears in the artifact>"
    location: <line number or section>
    class: QUANT | ATTRIBUTED | MECHANISM | INFERENCE
    verdict: RESOLVED | SCOPE-MISMATCH | DISPUTED | ATTRIBUTED-ONLY | UNRESOLVED | DROPPED
    passage: source <id> / passage <id> | stub <id> | none
    scope_match: <one line: which scope axes were confirmed> | n/a
    regrounded: parity (frozen) | live URL re-read <date> | quality_passed (trust exception) | n/a
    disposition: n/a | ingest-now | queue | escalate | drop
    note: <free text: hunt rungs tried, version differences, dispute text>

Rules the validator enforces: RESOLVED requires non-empty `passage`, `scope_match`,
`regrounded`. Any other non-DROPPED verdict requires a real disposition.
SCOPE-MISMATCH and DISPUTED are artifact defects — their disposition must be
`drop` or `escalate`, never `queue`/`ingest-now` (queueing an ingest does not fix
wrong scope in the artifact). `status: PASS` is only legal when every claim is
RESOLVED, and exit 0 additionally requires the artifact hash to match.

## Escalation format (`escalation.md`)

**escalation.md is an ACTION-ONLY list for the user.** It holds only what needs THEIR hand —
nothing else. Status, diagnosis, claim counts, and your own reasoning do NOT go here:
they belong in the ledger (per-claim) and the Phase 8 BLUF report. The test for a line
in this file: *does it hand the user a fix to apply or a source to pull?* If not, it is not
an escalation. The failure mode this format exists to prevent: the action buried under
explanatory prose (or duplicated from the queue), so the user can't tell what they're actually
being asked to do. They should open this file, apply the fixes, close it.

Each escalation is one of two TYPES. Label every item with its type. **Source capture
is NOT an escalation type** — an ingest-now or queue source belongs in
`ingest-todo.md`, and escalation.md must never re-list it (that duplicate list was the
original confusion). escalation.md holds only what the queue cannot express:

- **DEFECT** — a SCOPE-MISMATCH or DISPUTED factual error in the artifact: a wrong
  sentence the user should correct. This is NOT a y/n decision (a wrong fact always gets
  fixed); the entry's job is to hand the user the exact edit, not ask permission. It
  carries the verbatim current text and the proposed replacement, so they can paste it (or
  tells check to make the swap in conversation). Voice/prose is never a DEFECT — only a
  factual/scope/attribution error.
- **PULL** — a gated source (Cloudflare binary, login/purchase wall) automation could
  not fetch; needs the user's manual pull (rung 3 of the Phase 5 cascade).

**Each item parses its fields onto their own labeled lines** — never run them together
in one sentence. Every item carries a `File:`/`Location:` line with the DIRECT path
(absolute filesystem path or full URL — never "the doc" or "see source"). If no direct
path exists, write `no direct path — <where to look>` rather than omitting the line.

**DEFECT must quote verbatim on BOTH sides** (the Phase 6 re-read rule): re-read the
artifact's exact lines and copy them into `Current:` character-for-character; never
reconstruct from the ledger note or memory. The `Replace:` block is the corrected text,
ready to paste — and because the user WILL paste it on trust, every figure/attribution in
`Replace:` is itself a claim that must trace to a corpus passage. Draw the replacement
values from the welded passage (re-read it), and record that passage on a `Source:` line
right under `Replace:`. A `Replace:` block with a number that has no passage behind it is
the exact failure check exists to prevent, smuggled in through the fix instead of the
draft. If the correct value isn't in the corpus (e.g. the right source isn't ingested),
the disposition is not DEFECT-with-a-fix — it's drop the claim, or queue the source and
leave the defect open; never invent the replacement from world knowledge.

Format — a `## Fix (N)` section (and `## Pull (N)` if any), then the queue-pointer footer:

    # Needs the user — <date> — <artifact>

    <one line: how many defects, and that source capture is in the queue, not here>

    ## Fix (N)

    - [ ] **A. [DEFECT] §<loc> <one-line what>**
          File: <absolute artifact path> — line <n> (or §<section>)
          Current:
            <the artifact's exact text, verbatim>
          Replace:
            <the corrected text, ready to paste>
          Source: <corpus passage the Replace values trace to: source <id> / passage <id>>
          Why: <one line: the scope/attribution error and the source that disproves it>
          Evidence: ledger C<n>

    ## Pull (N)   ← only if a gated source needs the user's hand

    - [ ] **B. [PULL] <source name>**
          What: <what it backs, ≤1 line>
          Location: <gated source URL>
          Land at: <absolute path the pulled file should be saved to>
          Tried: <rungs, e.g. WebFetch, Firecrawl>  Need: <e.g. manual PDF download (Cloudflare-gated binary)>
          For: C<n>, C<m>

    ## Source capture (NOT here — in the queue)

    <≤3 terse lines: the N unresolved claims are sources not yet ingested, all queued in
    ingest-todo.md under "From lore:check" — act on them THERE. Name the one ingest-now
    candidate (if any) so the user can greenlight it in chat. No source re-listed here.>

Rules: a DEFECT carries verbatim `Current:`/`Replace:` blocks, a `File:` line with the
absolute path + line, a `Source:` line tracing the `Replace:` values to a corpus passage,
and an `Evidence: ledger C<n>` pointer; a PULL carries `Location:` + `Land at:`. If a run
produces no defects and no pulls, write no escalation.md — say "no escalations" in the
Phase 8 report instead. Source capture alone never warrants the file: that is what
`ingest-todo.md` is for.

## Queue format (append to `$LORE_HOME/ingest-todo.md`)

Under the `## From lore:check` section:

    - [ ] <source name/description> — <best URL or "no URL confirmed"> — for: <artifact> C<n> — <one line: why valuable> (queued <YYYY-MM-DD>)

Queue rules: (1) **Dedup** — before appending, search the section for the source;
if it is already queued, extend the existing entry's `for:` list with the new
artifact + claim ids instead of writing a new entry (the same upstream sources
back claims across many docs). (2) **Client scope** — entries from a client-scoped
run carry a `[client:<slug>]` tag and keep the description generic (claim id +
doc name, never the claim's figure text): no client-internal numbers land in
ingest-todo.md.

## What check does NOT do

- Draft or edit the artifact, or run voice. Voice and copy edits → your own voice and copy-editing skills,
  in conversation.
- Set `quality_passed` (the user only, Gate E).
- Synthesize across sources into conclusions. Thematic synthesis is the open
  "report" slot, run manually under Gates C + D until it earns a skill. check is
  per-claim.
- Decide that the corpus supports a conclusion. "Lore informs, it does not decide"
  — check verdicts claims; it never cherry-picks passages to support a wanted
  answer.

## Arm's-reach map (where everything else lives)

- **Gates (full text):** `${CLAUDE_PLUGIN_ROOT}/shared/quality-gates.md`.
- **House rules** (IP boundary, house style, voice pass): the operator's
  `$LORE_HOME/context-profile.md`. Gate F applies them.
- **Ingest worklist:** `$LORE_HOME/ingest-todo.md`.
- **Downstream design systems** (blog citation components, deliverable templates): out
  of scope for this plugin. Point to them from `context-profile.md` if you have them;
  any document generator should treat a passing VERIFY ledger as its citation gate.

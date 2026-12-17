# /lore: Handoff Contracts

What each skill writes and what reads it next. The suite is demand-driven, not a
pipeline: a content or client need produces claims, claims demand grounding,
grounding drives ingest. Every transition pauses for the user EXCEPT one: check ->
ingest, after the user approves an `ingest-now` disposition during a VERIFY run.

```
        (content need, in conversation)
                   │
                   v
check LOOKUP ──> draft (conversation + voice skills) ──> check VERIFY
                                                              │
                  ┌───────────────────────────────────────────┤
                  │                                           │
        (user approves ingest-now)                  unresolved leftovers
                  v                                           v
           [auto] /lore:ingest ──> re-VERIFY     ingest queue (`ingest-todo.md`,
                                                  `source_stubs`) + escalation
                                                  list (needs the user)
```

## /lore:ingest

- **Reads:** a source (path or URL) passed as `$ARGUMENTS`; context-profile (tiers,
  standing sources); quality-gates (Gate A capture-fidelity, Gate B claim map).
- **Writes:**
  - A parity copy at `$LORE_HOME/sources/<slug>.md` (per parity-template.md) for
    `re_mined` sources; none for `single_draw`.
  - The original artifact at `$LORE_HOME/originals/<slug>.<ext>` when there is a
    local PDF/image/scan (the verifiable pointer-back; none for pure-web + live URL).
  - `sources` + `passages` rows in lore.db (per db-helpers.md, all-or-nothing write).
    `status = 'ingested'`.
- **Contract for check:** a search of lore.db returns `source_id + heading +
  anchor + parity_file_path`; the reader opens the parity copy for full context.
  **When `parity_file_path IS NULL` (a `single_draw` source) there is no parity copy
  and none is needed — the welded `snippet` is the full context. check MUST read
  NULL as "snippet complete," never as "context missing" or a defect.**

## /lore:check

- **Reads:** an artifact path (VERIFY) or a topic (LOOKUP) as `$ARGUMENTS`; lore.db
  (FTS5, allowlist-scoped) + the parity copies it points to; quality-gates (Gate C,
  Gate E advance-only, Gate F, the inference rule); context-profile (tier lens
  during source hunts).
- **Writes:** `$LORE_HOME/checks/<YYYY-MM-DD>--<artifact-slug>/ledger.md` +
  `escalation.md`; queue appends to `$LORE_HOME/ingest-todo.md` ("From
  lore:check" section); `source_stubs` rows for known-but-unfetchable sources. May
  advance a source `ingested` -> `verified` after re-grounding. NEVER edits the
  artifact (fixes happen in conversation) and NEVER sets `quality_passed`.
- **The one automated handoff:** an `ingest-now` disposition, after user approval,
  invokes `/lore:ingest` for that source; the claim re-resolves when the ingest
  completes.
- **Short-form (LinkedIn) contract:** the ledger IS the citation sidecar; the
  surface text stays clean of inline citations.
- **Re-run rule:** VERIFY is only valid after the LAST text mutation; any voice or
  copy edit after a PASS invalidates the PASS.

## Report (open slot, not a skill)

Cross-source synthesis (thematic reports, contradiction surfacing as a first-class
section, gap analysis) is deliberately unbuilt. The next real synthesis need runs
manually in conversation under Gates C + D (quality-gates.md); its friction log
decides whether a report skill earns a build. check's LOOKUP mode covers the
day-to-day slice (topic -> welded passages).

## Status lifecycle (across the chain)

`ingested` (ingest writes) -> `verified` (check may advance after re-grounding) ->
`quality_passed` (the OWNER sets after read-through; never an agent). See quality-gates
Gate E. A parity file that is moved or deleted dangles its db row; an integrity
check belongs to ingest's own cycle (noted, out of scope).

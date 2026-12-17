# lore.db Access Contract (documented SQL patterns)

## Contents

- The db is a search engine, NOT the source of truth (read this first)
- MANDATORY pragmas
- `.bail on` is MANDATORY on every multi-statement write (all-or-nothing depends on it)
- Introspect first (project rule)
- Dedup lookup (R2 — run BEFORE transcription, never after)
- Write: ingest a source (all-or-nothing, THREE tables)
- Bulk ingest (small batches)
- Re-ingest a single source (triage teardown + re-extract)
- Search: find passages by query
- Filter by classification (db owns all judgments)
- Source scoping: confidentiality (client_scope) + audience
- Source stubs: pre-ingest "known but unresolved" sources
- Rank by recency (publication date — anti-laundering contract)
- Update a source's status (trust certification)
- Review to-do list (R3 — open flags across the corpus)
- Maintenance (runtime INSERTs, not schema)
- Frozen-schema constraints (do not violate)


All `/lore:` skills read and write `lore.db` through the patterns below. These
are documented SQL, not a code library: skills call `sqlite3` directly. Keep every
skill on the identical patterns so the schema can stay frozen.

## The db is a search engine, NOT the source of truth (read this first)

The truth is the parity copy on disk. lore.db only helps you FIND which parity file
and where in it. **Never answer a question from a db skim alone.** A search returns a
`source_id + heading + anchor + parity_file_path`; you then OPEN the parity copy and
read the located section (or the whole file) for the actual context: denominator,
YoY-vs-level framing, footnotes, subgroup scope, qualifiers. The db row
is a pointer; the snippet is a lure to the right page, not the evidence. Trusting the
snippet without reading the parity section is the failure mode this whole
architecture exists to prevent. This is why the columns are deliberately few: more
columns would tempt you to believe the index instead of reading the source.

- **DB path:** $LORE_HOME/lore.db`. **Test/scratch override:** if the
  environment variable `LORE_DB` is set, all `sqlite3` invocations in this skill
  set MUST use `"$LORE_DB"` as the target instead of the canonical path. The
  override exists only for fidelity/parity tests against a copy; production
  ingest leaves it unset.
- **Schema:** `${CLAUDE_PLUGIN_ROOT}/shared/schema.sql` (the frozen source of truth)
- **Parity copies:** `$LORE_HOME/sources/<slug>.md`, flat. `parity_file_path` is stored
  RELATIVE to `$LORE_HOME/` (e.g. `sources/clinic-access-survey-2024.md`).
- **Original artifacts** (PDF/image/scan): `$LORE_HOME/originals/<slug>.<ext>`,
  flat. `original_path` is stored RELATIVE to `$LORE_HOME/` (e.g.
  `originals/clinic-access-survey-2024.pdf`); null for pure-web sources with a live URL.
  The parity `.md` is what you read; the original is kept only as the verifiable
  pointer-back. `source_format` records what the original was.

## MANDATORY pragmas

```sql
PRAGMA trusted_schema=ON;   -- REQUIRED on every write AND search session.
PRAGMA foreign_keys=ON;     -- enforce source_id references.
```

`trusted_schema=ON` is not optional. The FTS5 sync triggers write to a virtual
table; without this pragma the sqlite3 CLI rejects the INSERT/UPDATE/DELETE with
`unsafe use of virtual table "passages_fts"`. Put both pragmas at the top of every
heredoc / `.read` script.

## `.bail on` is MANDATORY on every multi-statement write (all-or-nothing depends on it)

The sqlite3 CLI does NOT auto-rollback an open transaction when a statement errors: by
default it prints the error, keeps going, and the trailing `COMMIT` commits whatever
statements DID succeed. That silently breaks the all-or-nothing guarantee (a `sources`
row commits while its `review_notes` insert failed). Start every write heredoc with
`.bail on` as the FIRST line: on the first statement error the CLI stops before `COMMIT`,
the open transaction is never committed, and the partial rows roll back. Verified
2026-05-29: without `.bail on` a forced FK failure left orphaned sources+passages rows;
with it, the whole transaction rolled back cleanly.

## Introspect first

Before writing any SELECT, run `PRAGMA table_info(sources);`,
`PRAGMA table_info(passages);`, and `PRAGMA table_info(review_notes);`. Do not assume
columns from memory.

## Dedup lookup (R2 — run BEFORE transcription, never after)

Transcription is the expensive Opus step. Decide new-vs-skip-vs-drift FIRST, using the
canonical URL + content hash computed in place (before any move). Compute the hash with
the bundled `ingest-validate hash` command (raw sha256 for binaries, normalized-text
sha256 + SimHash for web), then:

```bash
$VENVPY .../scripts/ingest_validate.py find-source <url>
```

It returns `matches[]` (id, content_hash, hash_basis, simhash, parity_file_path, status). Use it
instead of hand-written SQL: `source_url` is stored as given, so `WHERE source_url = <canonical>`
misses any `www.` or tracking-parameter URL and the source gets ingested twice.

- No row → NEW source, proceed to capture + transcribe.
- Row with `content_hash = :hash` → SKIP (already ingested; ask before any overwrite).
- Row with a different `content_hash` → potential DRIFT. Compare the 64-bit SimHash
  Hamming distance first: <=3-4 bits is residual volatility (treat as the same, skip),
  larger is a real change (offer a dated version). Never spend Opus tokens before this
  decision resolves to NEW or a confirmed dated re-ingest.

## Write: ingest a source (all-or-nothing, THREE tables)

The parity `.md` file is the source of truth. Write it to disk FIRST, then record the
db rows. Wrap `sources` + `passages` + `review_notes` in ONE transaction so a partial
ingest can never leave a `sources` row pointing at passages or flags that did not commit.
Record `parity_file_path` when the file exists; record `original_path` only AFTER the
move succeeds (the move happens after this transaction commits, see the ordering note).

**Which pipeline step supplies each non-obvious value.** The INSERT lists the full writable
`sources` column set, but the values are NOT all known at the same moment:
- `date_published` + `date_published_precision` — resolved in the publication-date step (skill
  T10 fallback chain: stated > pdf_metadata > ingestion_fallback). Pass the resolved pair in.
- `freshness_contract` — resolved by the freshness confirm step (frozen | point_in_time; an
  `excluded` source is REFUSED and never reaches this INSERT). Pass the confirmed value in.
- `original_path` — always NULL here; set by a later UPDATE after the file move (ordering note).
- `source_url` (`:url`): for a PDF, this is now the upstream URL from `ingest-validate
  source-url` (XMP/annotation), NOT NULL when one was found. The local PDF remains the
  verifiable artifact via `original_path`. NULL only when the PDF carried no URL and the user had none.
- `reachability` (`:reachability`): `live | gated | dead` from `source-url --ping`, or NULL
  when unchecked (no ping / no URL). Advisory only; never gates the write.
- `client_scope` + `audience` — resolved in the scope step (skill 5c) and validated fail-closed by
  `ingest-validate validate-scope` before the write; empty client_scope = public, empty audience = research.
- `capture_mode` (`:capture_mode`): `single_draw | re_mined`, the SURVEY's re-mine judgment.
  `re_mined` (default/legacy) carries a `parity_file_path`; `single_draw` writes
  `parity_file_path = NULL` (the lightweight path — schema allows it since the 2026-06-06 migration).
- `skipped_figures` (`:skipped_figures`): count of figures skipped as unparseable (two-pass figure
  rule), or NULL/0. Usually 0/NULL on `single_draw` (one stat, no figures); set on `re_mined`
  chart-dense sources where some figures could not be confidently parsed.

```sql
.bail on
PRAGMA trusted_schema=ON;
PRAGMA foreign_keys=ON;
BEGIN;
-- :parity_path is NULL when :capture_mode = 'single_draw' (no parity file); the row's welded
-- snippet is the only catalogued context in that case. The weld itself is enforced by the human
-- weld-test at capture (posture-rules.md); frontmatter-check --capture-mode single_draw runs
-- before this write as a fail-closed PRESENCE floor (scope token + spine present, weld
-- "unverified"), not a weld proof. For 're_mined' :parity_path is the relative <slug>.md path.
INSERT INTO sources
  (source_name, source_url, source_tier, source_type, domain, confidence,
   population, geography, jurisdiction, comparison_basis, date_of_data,
   parity_file_path, source_format, original_path, reachability,
   content_hash, hash_basis, simhash, status, ingested_at, last_verified,
   date_published, date_published_precision, freshness_contract,
   client_scope, audience, skipped_figures, capture_mode)
VALUES
  (:name, :url, :tier, :type, :domain, :confidence,
   :population, :geography, :jurisdiction, :comparison_basis, :date_of_data,
   :parity_path, :source_format, NULL, :reachability,   -- original_path set after the move; :parity_path NULL for single_draw
   :content_hash, :hash_basis, :simhash, 'ingested', :now, :now,
   :date_published, :date_published_precision, :freshness_contract,
   :client_scope, :audience, :skipped_figures, :capture_mode);    -- scope validated by `validate-scope` first
-- capture the new source id, then insert all passages for it:
INSERT INTO passages (source_id, heading, anchor, snippet, has_table, has_inference)
VALUES (:source_id, :heading, :anchor, :snippet, :has_table, :has_inference);
-- ... one row per passage ...
-- then one review_notes row per flag raised during capture/transcription (may be zero):
INSERT INTO review_notes (source_id, flag_type, anchor, note)
VALUES (:source_id, :flag_type, :anchor, :note);
-- ... one row per flag ...
COMMIT;
```

`last_insert_rowid()` returns the new `sources.id` within the same connection — but ONLY
immediately after the `sources` INSERT. It drifts: after the first `passages` INSERT it
returns the LAST passage rowid, not the source id, so a multi-passage write that chains a
literal `last_insert_rowid()` into later INSERTs will bind the wrong FK and fail (`.bail on`
rolls it back cleanly, but it costs a retry). Capture the source
id ONCE right after the sources INSERT and reuse it, e.g.:
```sql
INSERT INTO sources (...) VALUES (...);
CREATE TEMP TABLE _sid AS SELECT last_insert_rowid() AS id;
INSERT INTO passages (source_id, ...) SELECT id, ... FROM _sid;  -- repeat per passage
INSERT INTO review_notes (source_id, ...) SELECT id, ... FROM _sid;
```

**Ordering (do NOT make the move part of the transaction).** A filesystem move and a
SQLite COMMIT are not one atomic operation. Sequence: (1) write parity file, (2) COMMIT
the three-table transaction above, (3) move the original to `originals/<slug>.<ext>` and
`UPDATE sources SET original_path = :rel_path WHERE id = :id`. If the move fails, leave
`original_path` NULL and flag for manual repair; the ingest is still valid because the
parity copy is the truth. On a transaction rollback, the original is left UNMOVED so the
run is idempotently re-runnable (R2 dedup skips the ones that did commit).

## Bulk ingest (small batches)

For a batch (folder ingest), insert all base rows inside ONE transaction, then rebuild
the index once rather than firing per-row triggers. Each source is its own atomic unit
within the batch: parity file written, then sources + passages + review_notes for that
source. Rebuild the FTS index a single time after the whole folder run.

```sql
.bail on
PRAGMA trusted_schema=ON;
BEGIN;
-- ... many INSERTs into sources + passages + review_notes ...
COMMIT;
INSERT INTO passages_fts(passages_fts) VALUES('rebuild');
```

## Re-ingest a single source (triage teardown + re-extract)

The full triage state machine lives in `skills/ingest/SKILL.md` (T1-T8); this is just the
DB write shape. A re-ingest tears down ONE source's rows and re-inserts fresh ones in a
single transaction, then verifies the index. The teardown DELETEs fire the AFTER DELETE
trigger, which replays the OLD passage values into the FTS index, so the index stays
correct WITHOUT a full rebuild.

```sql
.bail on
PRAGMA trusted_schema=ON;
PRAGMA foreign_keys=ON;
BEGIN;
DELETE FROM review_notes WHERE source_id = :id;
DELETE FROM passages     WHERE source_id = :id;   -- AFTER DELETE trigger reindexes the FTS
-- ... re-INSERT the fresh passages + review_notes for :id ...
UPDATE sources SET status='ingested', date_published=:dp,
       date_published_precision=:dpp, last_verified=NULL WHERE id = :id;
-- NOTE: this teardown UPDATE deliberately OMITS freshness_contract. The stored contract is
-- preserved by omission across a re-ingest (a re-ingest refreshes content, it does NOT
-- re-litigate the contract). Never add freshness_contract to this SET clause: doing so would
-- silently overwrite the human-confirmed contract. To CHANGE a source's contract, that is a
-- deliberate separate action, not a side effect of re-ingest.
COMMIT;
-- ALWAYS verify with the rowid cross-check (0 == in sync); rebuild ONLY if it returns > 0:
SELECT count(*) FROM passages p
WHERE NOT EXISTS (SELECT 1 FROM passages_fts_docsize d WHERE d.id = p.id);
```

**FTS-rebuild drift-note (reconciles with Maintenance below).** The unconditional
post-write `'rebuild'` shown in *Bulk ingest* and *Maintenance* does NOT apply to a
single-source re-ingest. Re-ingest runs the rowid cross-check ALWAYS and `'rebuild'` ONLY on a
detected mismatch — the DELETE/INSERT triggers already keep the index correct, and a
full-corpus rebuild on every single-source edit is wasteful (rebuild is for tombstone
defrag under frequent re-ingest, or after a bulk load). Detection MUST compare base ids to the
FTS shadow `passages_fts_docsize` table: `passages_fts` is external-content, so a `count(*)` on
it reads THROUGH to the base table and can never see a desynced/missing index row. Do NOT use
the FTS5 2-arg `('integrity-check', 1)` command — it needs SQLite >= 3.45.0 and errors on
older builds, so it is not a portable detector.

## Search: find passages by query

Returns `source_id + heading + anchor`. The caller then reads
`parity_file_path` for full context (the parity copy is the truth, the index only
points into it). **When `parity_file_path IS NULL` (a `single_draw` source) the welded
`snippet` IS the full context — read NULL as "snippet is complete," NOT "context missing";
a parity copy would hold nothing more.** `heading` is weighted 5x over `snippet`; bm25 is
negative so ASC puts best matches first.

```sql
PRAGMA trusted_schema=ON;
SELECT p.source_id, p.heading, p.anchor, s.parity_file_path
FROM passages_fts f
JOIN passages p ON p.id = f.rowid
JOIN sources  s ON s.id = p.source_id
WHERE passages_fts MATCH :query
ORDER BY bm25(passages_fts, 5.0, 1.0)
LIMIT :n;
```

bm25 weights are query-time only and NOT frozen. Tune them freely. Tokenizer is
`porter unicode61`, so `optimize` matches `optimizing`. For exact phrase use
double quotes inside the MATCH string: `MATCH '"guest checkout"'`.

## Filter by classification (db owns all judgments)

The filesystem encodes nothing but the file. Every judgment is a column, so filter
in SQL, never by folder:

```sql
PRAGMA trusted_schema=ON;
SELECT id, source_name, source_tier, domain, geography, status
FROM sources
WHERE domain = :domain AND source_tier <= :max_tier AND status = 'quality_passed'
ORDER BY source_tier, source_name;
```

**Dimensions are NOT columns; search the passages.** Subgroup, study
arm, industry and similar dimensions are deliberately not columns (a single annual
report spans many of each, so a column would flatten the information and lie). For
"statin adherence over 65", FTS-search the passages, then READ the parity copy
section. The columns above are only the coarse facts you sort the corpus by.

## Source scoping: confidentiality (client_scope) + audience

Two orthogonal axes scope which sources a query may surface. Both are plain TEXT, NO DB
CHECK; the allowed-sets are enforced fail-closed by `ingest-validate validate-scope`
before any write (mirrors status / freshness_contract).

- **client_scope** — `NULL` OR `'industry-research'` = public/shared. `industry-research` means
  "public secondary source, discovered during client work but NOT restricted"; only
  a genuinely confidential slug (listed in `$LORE_HOME/config.json`, e.g. `acme-client`) restricts a source to a context that
  explicitly names that slug. A leak of a confidential slug is a contract breach.
- **audience** — NULL = research (the default, client-facing benchmark). Other values:
  `marketing` (vendor/practitioner posts — a legitimate published-citation audience),
  `internal-ops` (the operator's own ops knowledge, e.g. an internal playbook),
  `competitive-intel`. A mismatch is wrong, not a breach.

**DEFAULT corpus (what check uses unless told otherwise): public sources, research +
marketing audience.** `industry-research` is public, and vendor/practitioner posts
(`marketing`) are citable, so both are in the default; `internal-ops` and
`competitive-intel` are explicit-pull only.

```sql
-- DEFAULT: public (NULL or industry-research) + research/marketing audience
WHERE (client_scope IS NULL OR client_scope = 'industry-research')
  AND (audience IS NULL OR audience IN ('research', 'marketing'))

-- Explicit client context: public + that one client, still research/marketing
WHERE (client_scope IS NULL OR client_scope IN ('industry-research', :slug))
  AND (audience IS NULL OR audience IN ('research', 'marketing'))

-- Explicit internal-ops pull ("what's our pricing thinking")
WHERE (client_scope IS NULL OR client_scope = 'industry-research')
  AND audience = 'internal-ops'
```

**FORBIDDEN-PREDICATE RULE (same discipline as the freshness_contract whitelist).** NEVER
write `audience != 'internal-ops'` or `client_scope != :other`. A `!=` lets NULL and any
FUTURE value (e.g. a later `sales` audience, a new confidential client slug) slip through
and leak into client reports. ALWAYS use the explicit-allowlist form. There is NO
cross-client mode: a query for client A must never surface client B's sources.

## Source stubs: pre-ingest "known but unresolved" sources

A stub records a source we know exists (cited somewhere) but have not captured yet (no
confirmed URL). Kept in `source_stubs`, NOT `sources`, because a stub has no captured claim
at all — distinct from a single_draw source, which DOES have a verified scope-welded claim
(just no parity file). (The `parity_file_path NOT NULL` constraint that originally also motivated
this separation was dropped 2026-06-06; the metadata-vs-claim distinction still justifies it.)

```sql
-- Write a stub (stub mode):
PRAGMA trusted_schema=ON;
INSERT INTO source_stubs (stub_name, stub_url, citing_doc, notes, client_scope, audience)
VALUES (:stub_name, :stub_url, :citing_doc, :notes, :client_scope, :audience);

-- The living to-do list (open stubs):
SELECT id, stub_name, stub_url, citing_doc, client_scope, audience
FROM source_stubs WHERE resolved_id IS NULL ORDER BY id;
```

**Promote a stub** (URL confirmed): run the full ingest pipeline (capture → parity copy →
passages → review_notes → three-table write), CARRYING the stub's `client_scope` +
`audience` onto the new sources row as overridable defaults (re-confirmed by the normal
scope prompt). Then mark the stub resolved:

```sql
PRAGMA trusted_schema=ON;
UPDATE source_stubs SET resolved_at = :now, resolved_id = :new_source_id WHERE id = :stub_id;
```

## Rank by recency (publication date — anti-laundering contract)

`date_published` is the best-available "how recent is this source" date, distinct from
`date_of_data` (when the data was COLLECTED) and `ingested_at` (when we captured it).
`date_published_precision` records WHICH fallback rung produced it:
`stated` (model-extracted title-page date) > `pdf_metadata` (PDF /CreationDate) >
`ingestion_fallback` (we had nothing, so we used `ingested_at`).

**Contract (T13): a recency ranking MUST treat `ingestion_fallback` as date-UNKNOWN, never
as recent.** Otherwise an undated old report ingested today launders itself to the top of a
"most recent" sort. Never `ORDER BY date_published` blindly — exclude or sink the fallback
rung:

```sql
PRAGMA trusted_schema=ON;
SELECT id, source_name, date_published, date_published_precision
FROM sources
WHERE date_published_precision IN ('stated','pdf_metadata')   -- known dates only
ORDER BY date_published DESC;
-- To include unknowns, sort them LAST regardless of the placeholder date:
--   ORDER BY (date_published_precision='ingestion_fallback'), date_published DESC;
```

## Update a source's status (trust certification)

A skill NEVER sets `status='quality_passed'` itself. the user sets it after a
read-through. Skills may advance `ingested` -> `verified` only.

```sql
PRAGMA trusted_schema=ON;
UPDATE sources SET status = :status, last_verified = :now WHERE id = :id;
```

## Review to-do list (R3 — open flags across the corpus)

`review_notes` holds one row per flag raised at ingest (unverified figure, approx-from-
figure, low-confidence, figure-framing, source-identity). The review queue is every open
flag on a source still at `status='ingested'`:

```sql
PRAGMA trusted_schema=ON;
SELECT s.id, s.source_name, r.id AS flag_id, r.flag_type, r.anchor, r.note
FROM sources s
JOIN review_notes r ON r.source_id = s.id
WHERE s.status = 'ingested' AND r.resolved = 0
ORDER BY s.id, r.flag_type;
```

the user checks off each flag individually as they verify it:

```sql
PRAGMA trusted_schema=ON;
UPDATE review_notes SET resolved = 1, resolved_at = :now WHERE id = :flag_id;
```

## Maintenance (runtime INSERTs, not schema)

```sql
PRAGMA trusted_schema=ON;
INSERT INTO passages_fts(passages_fts) VALUES('rebuild');             -- reindex from base table
SELECT count(*) FROM passages p
WHERE NOT EXISTS (SELECT 1 FROM passages_fts_docsize d WHERE d.id = p.id); -- 0 == index in sync
INSERT INTO passages_fts(passages_fts) VALUES('optimize');            -- after a large bulk load
```

## Frozen-schema constraints (do not violate)

- FTS5 has NO `ALTER TABLE` for indexed columns. Adding a searchable column means:
  drop `passages_fts` + its three triggers, recreate with the new column set, re-run
  the trigger DDL, then `'rebuild'`. Decide the indexed set (`heading`, `snippet`) now.
- Never name a column `rowid` or `rank`.
- Do not switch to `detail=column`/`detail=none` (breaks `snippet()`/`highlight()`).
- Extracted figures live in `passages.snippet` WITH their surrounding context. There
  is no `value`/`claim` column by design (parity-over-claims).
- Non-indexed additions are fine without an FTS rebuild. The 2026-05-29 ingest bump
  (`sources.content_hash`/`hash_basis`/`simhash` + the `review_notes` table) touched no
  FTS column, so it needed only plain `CREATE TABLE`/`ALTER TABLE ADD COLUMN`, never a
  drop/recreate/rebuild.

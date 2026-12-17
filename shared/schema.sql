-- lore.db schema (FROZEN as of 2026-05-28; deliberate bump 2026-05-29 for /lore:ingest:
-- added sources.content_hash/hash_basis/simhash (R2 dedup) + review_notes table (R3).
-- Neither touches the FTS5 indexed set, so no drop/recreate/rebuild was needed.
-- Deliberate bump 2026-05-30 for re-ingest triage + publication-date semantics:
--   (a) added sources.date_published + date_published_precision (publication-date fallback
--       chain, distinct from the collection-date date_of_data); additive, no FTS impact.
--   (b) DROPPED the status CHECK constraint: status is now plain TEXT, with the allowed set
--       (ingested|verified|quality_passed|reingesting) enforced fail-closed in the skill's
--       write logic, NOT the DB. Rationale: SQLite cannot ALTER a CHECK, so every future
--       status addition would otherwise need a full table rebuild; enforcing in the skill
--       makes future status additions zero-migration. Dropping the CHECK on an existing db
--       required the one-time FK-safe table-redefinition migration (see migrations/).
--   (c) added the 'reingesting' in-progress status (crash-idempotency guard for triage).)
-- All four /lore: skills depend on this. Do not alter the FTS5 indexed-column
-- set (heading, snippet), tokenizer, or detail options without a full
-- drop + recreate + 'rebuild' (FTS5 has no ALTER for indexed columns).
--
-- Location: $LORE_HOME/lore.db
-- Parity copies: $LORE_HOME/sources/<slug>.md (flat; the db owns ALL classification)
-- parity_file_path is stored RELATIVE to $LORE_HOME/ (e.g. "sources/clinic-access-survey-2024.md")
-- Original artifacts (PDF/image/scan): $LORE_HOME/originals/<slug>.<ext>; original_path
-- is stored RELATIVE to $LORE_HOME/ (e.g. "originals/clinic-access-survey-2024.pdf").
-- The parity .md is read for content; the original is kept only as the verifiable pointer-back.
--
-- Design principle: the full-fidelity parity .md copy is the source of truth.
-- This index only points INTO it. No atomized claims table; extracted figures
-- live in passages.snippet with their surrounding context intact.

PRAGMA foreign_keys = ON;

-- sources: one row per ingested source. The db is the single source of truth
-- for every classification judgment (tier, type, domain, etc.) so that the
-- filesystem never has to encode a judgment that can be re-assessed.
CREATE TABLE IF NOT EXISTS sources (
  id               INTEGER PRIMARY KEY,
  source_name      TEXT NOT NULL,
  source_url       TEXT,
  source_tier      INTEGER CHECK (source_tier IN (1,2,3)),  -- see context-profile tier hierarchy
  source_type      TEXT,               -- peer-reviewed | commissioned | platform-disclosure | case-study | practitioner | primary-law | secondary
  domain           TEXT,               -- your own label, e.g. public-health | economics | legal
  confidence       TEXT,               -- the source-strength judgment you sort by (rubric TBD per-skill cycle)
  population        TEXT,              -- who the source studied
  geography         TEXT,              -- where the data was sampled (incl. geo-specific behavior, e.g. SEA)
  jurisdiction     TEXT,               -- legal-domain: what law/region applies (US | EU | Global | country); null otherwise
  date_of_data     TEXT,               -- when the data was COLLECTED, not published (guards same-domain-wrong-year bypass)
  comparison_basis  TEXT,              -- what figures are measured against; denominator lives in the parity copy per-figure
  parity_file_path  TEXT,              -- relative path (from $LORE_HOME/) to the full-fidelity .md copy. NULL for single_draw sources (lightweight path, no parity file) -- was NOT NULL until the 2026-06-06 parity-nullable migration.
  source_format     TEXT,              -- what the ORIGINAL was: web | pdf | scanned-image | spreadsheet | whitepaper (provenance, not a gate)
  original_path     TEXT,              -- relative path (from $LORE_HOME/) to the original artifact (PDF/image/scan) when there is one; null for pure-web sources with a live URL
  -- status: NO DB CHECK by design (2026-05-30). The allowed set is enforced fail-closed in
  -- the skill write logic: ingested | verified | quality_passed | reingesting. Only the user
  -- sets quality_passed; 'reingesting' is the in-progress triage guard. Enforcing in the
  -- skill (not a CHECK) makes future status additions zero-migration (SQLite cannot ALTER a
  -- CHECK). An unrecognized status is a hard error before any write, never silently persisted.
  status            TEXT,
  ingested_at       TEXT,
  last_verified     TEXT,
  -- R2 dedup/drift keys. content_hash is the exact-match key checked (with the canonical
  -- URL) BEFORE transcription so Opus tokens are never spent on a skip. hash_basis records
  -- WHAT was hashed so comparisons are apples-to-apples: 'text' = sha256(normalized main
  -- text) for web; 'raw' = sha256(file bytes) for pdf/scanned-image/spreadsheet. simhash is
  -- a 64-bit token-shingle fingerprint stored as TEXT (decimal); on a content_hash mismatch
  -- the Hamming distance to the stored simhash decides residual-volatility vs real drift.
  content_hash      TEXT,              -- sha256 hex of the hashed basis (the exact-match dedup key)
  hash_basis        TEXT,              -- 'text' | 'raw' (what content_hash was computed over)
  simhash           TEXT,              -- 64-bit SimHash as a decimal string (web sources); null for raw-basis binaries
  -- DELIBERATELY NOT columns: subgroup/segment dimensions, denominator, findings,
  -- limitations. These are multi-valued / per-figure and flatten badly. They live in the
  -- parity copy + passages (FTS-searchable). The db is a search engine that POINTS to the
  -- truth; never trust a db skim, always read the located parity section for context.
  -- Publication-date semantics (2026-05-30). date_published is the best-available date a
  -- reader means by "how recent is this source", DISTINCT from date_of_data (collection) and
  -- ingested_at (capture). Populated by a precision-marked fallback chain (skill T10):
  --   stated title-page date (model prose-extract) > PDF /CreationDate (pdf only) > ingested_at.
  -- date_published_precision records WHICH rung produced it. A recency ranking MUST treat
  -- 'ingestion_fallback' as date-UNKNOWN, never as recent (anti-laundering contract, T13).
  -- These columns sit LAST to match the migrated live DB (added by the 2026-05-30 migration);
  -- keeping schema.sql column order identical to the live table prevents drift bugs.
  date_published            TEXT,      -- best-available publication date (see fallback chain)
  date_published_precision  TEXT CHECK (date_published_precision IN
                                ('stated','pdf_metadata','ingestion_fallback')),
  -- freshness_contract (2026-05-31). One of: frozen | point_in_time.
  --   frozen        = immutable by nature (dated PDF, paper, archived/dated article); the
  --                   "ingested once, never re-read" promise holds fully (~80% case).
  --   point_in_time = a live URL that can change silently (marketing/vendor/pricing page,
  --                   non-dated evergreen article); captured faithfully but stamped a snapshot.
  -- NO DB CHECK by design (mirrors the 2026-05-30 status-as-TEXT decision): the allowed set is
  -- enforced fail-closed in the skill write logic so future additions stay zero-migration.
  -- NULL = unclassified (pre-column rows). WHITELIST RULE: only freshness_contract='frozen'
  -- grants the trusted "never re-read / treat date as reliable" path. NULL and point_in_time
  -- both fall through to date-untrusted (same fail-closed posture as date_published_precision=
  -- 'ingestion_fallback'). A `!= 'point_in_time'` style check (which would treat NULL as safe)
  -- is FORBIDDEN. Added LAST to byte-match the migrated live DB (ALTER appends columns last).
  freshness_contract        TEXT,
  -- client_scope (2026-06-01). NULL = public (surfaced in all queries). A non-NULL value is a
  -- client slug (e.g. 'acme-client', from $LORE_HOME/config.json) and means this source may ONLY surface in a query context that
  -- explicitly names that slug. NO DB CHECK by design (allowed-set enforced fail-closed in the
  -- skill via ingest_validate.py validate-scope). Added LAST-but-one to byte-match the migrated
  -- live DB (the 2026-06-01 ALTER appended client_scope then audience, in that order).
  client_scope              TEXT,
  -- audience (2026-06-01). NULL = research (the default; client-facing benchmark). Other values:
  -- internal-ops | competitive-intel | marketing. Filters a source OUT of the default
  -- public-research corpus. FORBIDDEN-PREDICATE RULE (mirrors freshness_contract): a default
  -- query uses `audience IS NULL OR audience='research'`, NEVER `audience != 'internal-ops'`
  -- (a `!=` would leak NULL and any future value). NO DB CHECK (skill-enforced). Added LAST to
  -- byte-match the migrated live DB.
  audience                  TEXT,
  -- reachability (2026-06-01). Advisory provenance flag for source_url: live | gated | dead.
  -- NULL = unchecked/unknown (pre-column rows + URL-path sources that predate this). Captured
  -- ONCE at ingest by ingest_validate.py source-url --ping; NEVER blocks ingest. NO DB CHECK
  -- (skill-side, future values zero-migration). Added LAST to byte-match the migrated live DB.
  reachability              TEXT,
  -- skipped_figures (2026-06-06). Count of figures skipped as unparseable during ingest (the
  -- figure-skip coverage signal from the two-pass verification rule). NULL/0 = none skipped. A
  -- non-zero value flags a source whose FIGURE coverage is partial -- read it as "treat this
  -- source's figure coverage as incomplete", never as full coverage. Matters most on re_mined
  -- chart-dense sources; a single_draw source typically has 0 figures so this is usually NULL/0.
  skipped_figures           INTEGER,
  -- capture_mode (2026-06-06). single_draw | re_mined. The SURVEY's re-mine JUDGMENT, NOT a format
  -- check: "how much of this will you re-mine?" single_draw = one stat taken once -> lightweight
  -- path (parity_file_path NULL, one scope-welded passage, no parity transcription). re_mined =
  -- figure-dense/cited-many-ways (PDF OR a dense web page full of charts) -> heavy
  -- parity path. Orthogonal to source_format AND source_type; do NOT derive it from either. NO DB
  -- CHECK (skill-enforced, zero-migration). NULL on the 13 pre-migration rows = legacy heavy/re_mined
  -- (all have a parity file). Added LAST to byte-match the migrated live DB.
  capture_mode              TEXT
);

-- source_stubs: queryable pre-ingest "known but unresolved" sources (2026-06-01). A stub is a
-- source we know exists (cited somewhere) but have not yet captured (no confirmed URL). Kept here
-- (not in `sources`) because a stub is pure metadata with no captured claim: it is not a single_draw
-- source (which DOES have a verified scope-welded claim, just no parity file) -- it has no claim at
-- all yet. (Originally this separation also preserved the parity_file_path NOT NULL invariant on
-- `sources`; that constraint was dropped 2026-06-06, but the metadata-vs-claim distinction still
-- justifies the separate table.) On promote, the full ingest writes a real sources row and sets
-- resolved_at + resolved_id; client_scope + audience are carried forward as overridable defaults.
CREATE TABLE IF NOT EXISTS source_stubs (
  id           INTEGER PRIMARY KEY,
  stub_name    TEXT NOT NULL,
  stub_url     TEXT,
  citing_doc   TEXT,
  notes        TEXT,
  client_scope TEXT,
  audience     TEXT,
  resolved_at  TEXT,
  resolved_id  INTEGER REFERENCES sources(id)
);

CREATE INDEX IF NOT EXISTS idx_source_stubs_open ON source_stubs(resolved_id);

-- legal_status: is the law behind a source still good? One row per legal source, written only by
-- legal_status.py (which also creates this table in corpora that predate it, so no migration).
-- status: active | pending | superseded | overturned, enforced in the script.
CREATE TABLE IF NOT EXISTS legal_status (
  source_id    INTEGER PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE,
  status       TEXT NOT NULL,
  checked_at   TEXT NOT NULL,
  evidence_url TEXT NOT NULL,
  note         TEXT
);

-- passages: searchable sections pointing INTO the parity copy.
CREATE TABLE IF NOT EXISTS passages (
  id          INTEGER PRIMARY KEY,
  source_id   INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
  heading     TEXT,                    -- section heading in the parity copy
  anchor      TEXT,                    -- page number / markdown anchor to locate it
  snippet     TEXT,                    -- the passage text (extracted structured data lives here, in context)
  has_table   INTEGER NOT NULL DEFAULT 0,   -- 1 if this passage tabulates a graph/chart/figure
  has_inference INTEGER NOT NULL DEFAULT 0   -- 1 if this passage contains an [INFERENCE]-tagged derivation
);

CREATE INDEX IF NOT EXISTS idx_passages_source ON passages(source_id);

-- R2 dedup lookup: the pipeline checks (source_url, content_hash) BEFORE transcription.
CREATE INDEX IF NOT EXISTS idx_sources_dedup ON sources(source_url, content_hash);

-- review_notes: per-source, per-flag review to-do items (R3). One row per flag, so the user
-- can check off each flag individually as they verify it and query open flags across the
-- whole corpus. Does NOT touch the FTS5 indexed set. The ingest all-or-nothing write spans
-- THREE tables (sources + passages + review_notes) in one transaction.
CREATE TABLE IF NOT EXISTS review_notes (
  id          INTEGER PRIMARY KEY,
  source_id   INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
  flag_type   TEXT NOT NULL,    -- per-figure: unverified | approx_from_figure | low_confidence | figure_framing | source_identity
                                -- whole-source: quarantine (do NOT cite until re-ingested; report/find should refuse a source with an unresolved quarantine flag)
  anchor      TEXT,             -- page / heading so the reviewer jumps to it in the parity copy
  note        TEXT,             -- what to check, in words
  resolved    INTEGER NOT NULL DEFAULT 0,  -- 0 pending | 1 resolved/dismissed (per-flag check-off)
  resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_review_notes_source ON review_notes(source_id);
CREATE INDEX IF NOT EXISTS idx_review_notes_open ON review_notes(resolved, flag_type);

-- FTS5 external-content index over passage text.
-- External-content (content='passages') chosen over contentless so snippet()/
-- highlight() keep working. Tokenizer porter+unicode61 stems research prose.
CREATE VIRTUAL TABLE IF NOT EXISTS passages_fts USING fts5(
  heading, snippet,
  content='passages', content_rowid='id',
  tokenize='porter unicode61 remove_diacritics 2'
);

-- Sync triggers. The 'delete' command MUST replay OLD values or the index
-- silently corrupts. These are the exact required forms.
CREATE TRIGGER IF NOT EXISTS passages_ai AFTER INSERT ON passages BEGIN
  INSERT INTO passages_fts(rowid, heading, snippet) VALUES (new.id, new.heading, new.snippet);
END;

CREATE TRIGGER IF NOT EXISTS passages_ad AFTER DELETE ON passages BEGIN
  INSERT INTO passages_fts(passages_fts, rowid, heading, snippet) VALUES('delete', old.id, old.heading, old.snippet);
END;

CREATE TRIGGER IF NOT EXISTS passages_au AFTER UPDATE ON passages BEGIN
  INSERT INTO passages_fts(passages_fts, rowid, heading, snippet) VALUES('delete', old.id, old.heading, old.snippet);
  INSERT INTO passages_fts(rowid, heading, snippet) VALUES (new.id, new.heading, new.snippet);
END;

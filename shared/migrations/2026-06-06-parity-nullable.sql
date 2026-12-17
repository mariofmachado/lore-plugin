-- Migration: make parity_file_path nullable + add skipped_figures + capture_mode (2026-06-06)
-- Run ONCE against $LORE_HOME/lore.db. ALWAYS back up + test on a COPY first, then run live.
--
-- Why a table rebuild: SQLite has no `ALTER COLUMN`, so dropping the NOT NULL on
-- parity_file_path requires the FK-safe create-copy-drop-rename redefinition (same shape as
-- migrations/2026-05-30-reingest-triage-and-pubdate.sql PART 2). While the table is being
-- rebuilt we also append two columns for free:
--   parity_file_path  TEXT NOT NULL -> TEXT   (nullable for single_draw sources, no parity file)
--   skipped_figures   INTEGER  NEW            (figure-skip coverage count; NULL/0 = none skipped)
--   capture_mode      TEXT     NEW            (single_draw | re_mined; the survey re-mine judgment)
-- FTS5 is tied to `passages`, NOT `sources`, so this touches neither passages nor the FTS index:
-- no FTS rebuild needed.
--
-- The new column ORDER (skipped_figures then capture_mode appended LAST, after reachability)
-- matches the ALTER-appends-last convention every prior migration used, so a fresh schema.sql
-- build byte-matches the live table and verify_schema_match.py stays green.
--
-- BEFORE running live:
--   cp lore.db "lore.db.bak-2026-06-06-pre-parity-nullable"
--   sqlite3 <copy> < this file
-- AFTER running, verify (on the copy, then live):
--   PRAGMA integrity_check;        -- must be 'ok'
--   PRAGMA foreign_key_check;      -- must return no rows
--   SELECT count(*) FROM sources;  -- must equal the pre-migration row count (13)
--   -- parity_file_path must now be nullable (notnull=0):
--   SELECT name, "notnull" FROM pragma_table_info('sources') WHERE name='parity_file_path';
--   -- capture_mode must be the LAST column, skipped_figures second-to-last:
--   SELECT name FROM pragma_table_info('sources') ORDER BY cid DESC LIMIT 2;

-- ===== DOUBLE-APPLY GUARD (run-once safety) =====
-- PART below is a DESTRUCTIVE DROP TABLE + rename: a second apply must NEVER reach it. A plain
-- CREATE TABLE (NOT `IF NOT EXISTS`) succeeds exactly once; on a re-run it errors and `.bail on`
-- aborts the whole script before the destructive DROP/rename can run. Keep this FIRST.
.bail on
CREATE TABLE _migration_20260606_parity_nullable_applied (applied_at TEXT DEFAULT (datetime('now')));
INSERT INTO _migration_20260606_parity_nullable_applied DEFAULT VALUES;

-- ===== FK-safe table redefinition =====
-- Order is mandatory; the #1 corruption cause is reordering these steps.
PRAGMA foreign_keys=OFF;   -- step 1: BEFORE any table change; re-enabled after COMMIT.
-- legacy_alter_table stays OFF (default): the RENAME then auto-retargets child FK refs.

BEGIN;

-- sources_new: byte-identical to the LIVE table EXCEPT parity_file_path drops NOT NULL, plus
-- skipped_figures + capture_mode appended last. Column ORDER must match the live table exactly
-- (id..reachability), so the explicit INSERT...SELECT lines up.
CREATE TABLE sources_new (
  id               INTEGER PRIMARY KEY,
  source_name      TEXT NOT NULL,
  source_url       TEXT,
  source_tier      INTEGER CHECK (source_tier IN (1,2,3)),
  source_type      TEXT,
  domain           TEXT,
  confidence       TEXT,
  population        TEXT,
  geography         TEXT,
  jurisdiction     TEXT,
  date_of_data     TEXT,
  comparison_basis  TEXT,
  parity_file_path  TEXT,                 -- was NOT NULL; now nullable for single_draw sources
  source_format     TEXT,
  original_path     TEXT,
  status            TEXT,                 -- NO CHECK: enforced fail-closed in the skill
  ingested_at       TEXT,
  last_verified     TEXT,
  content_hash      TEXT,
  hash_basis        TEXT,
  simhash           TEXT,
  date_published            TEXT,
  date_published_precision  TEXT CHECK (date_published_precision IN
                                ('stated','pdf_metadata','ingestion_fallback')),
  freshness_contract        TEXT,
  client_scope              TEXT,
  audience                  TEXT,
  reachability              TEXT,
  -- NEW (2026-06-06):
  skipped_figures           INTEGER,      -- count of figures skipped as unparseable (coverage signal); NULL/0 = none
  capture_mode              TEXT          -- single_draw | re_mined; NO CHECK (skill-enforced, zero-migration)
);

-- Preserve id values EXACTLY so passages.source_id / review_notes.source_id FKs stay valid.
-- Explicit column list (NOT SELECT *): positional SELECT * would silently corrupt if order drifts.
-- The two new columns are omitted from the SELECT, so they default to NULL on every existing row
-- (all 13 are re_mined/heavy sources with a parity file — capture_mode NULL is read as legacy-heavy).
INSERT INTO sources_new (
  id, source_name, source_url, source_tier, source_type, domain, confidence,
  population, geography, jurisdiction, date_of_data, comparison_basis,
  parity_file_path, source_format, original_path, status, ingested_at,
  last_verified, content_hash, hash_basis, simhash,
  date_published, date_published_precision, freshness_contract,
  client_scope, audience, reachability
)
SELECT
  id, source_name, source_url, source_tier, source_type, domain, confidence,
  population, geography, jurisdiction, date_of_data, comparison_basis,
  parity_file_path, source_format, original_path, status, ingested_at,
  last_verified, content_hash, hash_basis, simhash,
  date_published, date_published_precision, freshness_contract,
  client_scope, audience, reachability
FROM sources;

DROP TABLE sources;                          -- drop BEFORE rename, never rename-first
ALTER TABLE sources_new RENAME TO sources;   -- child FKs auto-retarget (legacy_alter_table OFF)

-- Recreate the dedup index the old table had.
CREATE INDEX IF NOT EXISTS idx_sources_dedup ON sources(source_url, content_hash);

PRAGMA foreign_key_check;   -- MUST return no rows; any row = orphaned FK, abort the migration.

COMMIT;

PRAGMA foreign_keys=ON;

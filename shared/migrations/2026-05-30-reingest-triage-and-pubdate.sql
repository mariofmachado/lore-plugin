-- Migration: re-ingest triage + publication-date semantics (2026-05-30)
-- Run ONCE against $LORE_HOME/lore.db. ALWAYS test on a COPY first, then run live.
--
-- Two parts, in order:
--   PART 1 (additive): ADD COLUMN date_published + date_published_precision. No FTS impact,
--           no rebuild. Same low-risk class as the 2026-05-29 dedup-column bump.
--   PART 2 (table redefinition): DROP the status CHECK so status is plain TEXT. SQLite cannot
--           ALTER a CHECK, so this is the official FK-safe 12-step create-copy-drop-rename.
--           FTS5 is tied to `passages`, NOT `sources`, so this touches neither passages nor
--           the FTS index: no FTS rebuild needed for the migration itself.
--
-- After running, verify: PRAGMA integrity_check; PRAGMA foreign_key_check; and that
-- date_published_precision's CHECK is present while status has NO CHECK.

-- ===== DOUBLE-APPLY GUARD (run-once safety) =====
-- This migration is single-shot, but PART 2 is a DESTRUCTIVE DROP TABLE + rename: a
-- second apply must NEVER reach it. The sentinel below is the guard: a plain CREATE TABLE
-- (NOT `IF NOT EXISTS`) succeeds exactly once. On a re-run the table already exists, so the
-- statement errors ("table _migration_20260530_applied already exists") and `.bail on`
-- aborts the WHOLE script on that first error -- before any ALTER or the destructive
-- DROP/rename can run. Keep this as the FIRST statement. (To intentionally re-run on a
-- fresh restore, the sentinel simply won't exist yet.)
.bail on
CREATE TABLE _migration_20260530_applied (applied_at TEXT DEFAULT (datetime('now')));
INSERT INTO _migration_20260530_applied DEFAULT VALUES;

-- ===== PART 1: additive date columns =====
ALTER TABLE sources ADD COLUMN date_published TEXT;
ALTER TABLE sources ADD COLUMN date_published_precision TEXT
  CHECK (date_published_precision IN ('stated','pdf_metadata','ingestion_fallback'));

-- ===== PART 2: drop the status CHECK (FK-safe table redefinition) =====
-- Order is mandatory; the #1 corruption cause is reordering these steps.
PRAGMA foreign_keys=OFF;   -- step 1: BEFORE any table change; re-enabled after COMMIT.
-- legacy_alter_table stays OFF (default): the RENAME then auto-retargets child FK refs.

BEGIN;

-- sources_new: byte-identical to the LIVE table EXCEPT status has no CHECK. Column ORDER
-- must match the live table exactly (content_hash/hash_basis/simhash were ALTER-added last,
-- and the new date columns from PART 1 sit after original_path), so INSERT ... SELECT * lines up.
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
  parity_file_path  TEXT NOT NULL,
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
                                ('stated','pdf_metadata','ingestion_fallback'))
);

-- Preserve id values EXACTLY so passages.source_id / review_notes.source_id FKs stay valid.
-- Explicit column list (NOT SELECT *): if the live column order ever drifts from sources_new,
-- SELECT * would map columns positionally into the wrong slots and silently corrupt data.
INSERT INTO sources_new (
  id, source_name, source_url, source_tier, source_type, domain, confidence,
  population, geography, jurisdiction, date_of_data, comparison_basis,
  parity_file_path, source_format, original_path, status, ingested_at,
  last_verified, content_hash, hash_basis, simhash,
  date_published, date_published_precision
)
SELECT
  id, source_name, source_url, source_tier, source_type, domain, confidence,
  population, geography, jurisdiction, date_of_data, comparison_basis,
  parity_file_path, source_format, original_path, status, ingested_at,
  last_verified, content_hash, hash_basis, simhash,
  date_published, date_published_precision
FROM sources;

DROP TABLE sources;                          -- drop BEFORE rename, never rename-first
ALTER TABLE sources_new RENAME TO sources;   -- child FKs auto-retarget (legacy_alter_table OFF)

-- Recreate the dedup index the old table had.
CREATE INDEX IF NOT EXISTS idx_sources_dedup ON sources(source_url, content_hash);

PRAGMA foreign_key_check;   -- MUST return no rows; any row = orphaned FK, abort the migration.

COMMIT;

PRAGMA foreign_keys=ON;

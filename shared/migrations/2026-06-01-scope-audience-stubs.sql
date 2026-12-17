-- Migration: source scoping — client_scope + audience + source_stubs (2026-06-01)
-- Run ONCE against $LORE_HOME/lore.db. ALWAYS back up + test on a COPY first, then run live.
--
-- Fully ADDITIVE (no table redefinition, no DROP): two ADD COLUMN on sources + one new table.
--   No FTS impact, no rebuild: neither column is in the FTS5 indexed set (heading/snippet), and
--   FTS5 is tied to `passages`, NOT `sources`. Same low-risk class as the 2026-05-31
--   freshness-contract bump and the 2026-05-30 PART 1 date columns.
--   No CHECK is added on either column: the allowed-sets are enforced fail-closed in the skill
--   (ingest_validate.py validate-scope), mirroring the status / freshness_contract decision, so
--   future client slugs / audiences stay zero-migration.
--
-- BEFORE running live:
--   cp lore.db "lore.db.bak-2026-06-01-pre-scope-audience-stubs"
--   sqlite3 <copy> < this file
-- AFTER running, verify (on the copy, then live):
--   PRAGMA integrity_check;        -- must be 'ok'
--   PRAGMA foreign_key_check;      -- must return no rows
--   SELECT count(*) FROM sources;  -- must equal the pre-migration row count
--   -- both new columns must be the LAST two on sources, in this order:
--   SELECT name FROM pragma_table_info('sources') ORDER BY cid DESC LIMIT 2;  -- audience, client_scope
--   -- and verify_schema_match.py must exit 0 (fresh schema.sql build byte-matches live).

-- ===== DOUBLE-APPLY GUARD (run-once safety) =====
-- A plain CREATE TABLE (NOT `IF NOT EXISTS`) succeeds exactly once. On a re-run the table
-- already exists, the statement errors, and `.bail on` aborts the WHOLE script before any
-- ALTER re-runs (a second `ADD COLUMN client_scope` would otherwise error anyway, but the
-- sentinel makes the run-once contract explicit and consistent with prior migrations).
.bail on
CREATE TABLE _migration_20260601_applied (applied_at TEXT DEFAULT (datetime('now')));
INSERT INTO _migration_20260601_applied DEFAULT VALUES;

-- ===== Axis 1: confidentiality (NULL = public) =====
ALTER TABLE sources ADD COLUMN client_scope TEXT;

-- ===== Axis 2: audience (NULL = research, the default) =====
ALTER TABLE sources ADD COLUMN audience TEXT;

-- ===== source_stubs: queryable pre-ingest "known but unresolved" sources =====
CREATE TABLE source_stubs (
  id           INTEGER PRIMARY KEY,
  stub_name    TEXT NOT NULL,        -- attribution string as found in the citing doc
  stub_url     TEXT,                 -- candidate URL if known, else NULL
  citing_doc   TEXT,                 -- which file cited this
  notes        TEXT,                 -- context from the citing document
  client_scope TEXT,                 -- same semantics as sources.client_scope (carried forward on promote)
  audience     TEXT,                 -- same semantics as sources.audience (carried forward on promote)
  resolved_at  TEXT,                 -- set when promoted to a full sources row
  resolved_id  INTEGER REFERENCES sources(id)  -- FK to the sources row once found
);

CREATE INDEX IF NOT EXISTS idx_source_stubs_open ON source_stubs(resolved_id);

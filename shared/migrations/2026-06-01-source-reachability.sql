-- Migration: source_url reachability flag — sources.reachability (2026-06-01)
-- Run ONCE against $LORE_HOME/lore.db. ALWAYS back up + test on a COPY first, then run live.
--
-- Fully ADDITIVE: one ADD COLUMN on sources. No FTS impact (FTS5 is tied to `passages`, not
-- `sources`; reachability is not in the indexed set). Same low-risk class as the 2026-06-01
-- scope/audience bump. No CHECK: allowed-set (live|gated|dead, NULL ok) is skill-enforced, so
-- future values stay zero-migration.
--
-- BEFORE running live:
--   cp lore.db "lore.db.bak-2026-06-01-pre-source-reachability"
--   sqlite3 <copy> < this file
-- AFTER running, verify (on the copy, then live):
--   PRAGMA integrity_check;        -- must be 'ok'
--   PRAGMA foreign_key_check;      -- must return no rows
--   SELECT count(*) FROM sources;  -- must equal the pre-migration row count
--   -- reachability must be the LAST column on sources:
--   SELECT name FROM pragma_table_info('sources') ORDER BY cid DESC LIMIT 1;  -- reachability
--   -- and verify_schema_match.py must exit 0 (fresh schema.sql build byte-matches live).

-- ===== DOUBLE-APPLY GUARD (run-once safety) =====
-- A plain CREATE TABLE (NOT `IF NOT EXISTS`) succeeds exactly once; on a re-run it errors and
-- `.bail on` aborts the whole script before the ALTER re-runs. The sentinel name is
-- feature-specific: a generic _migration_20260601_applied already exists from the same-date
-- scope/audience migration, so a shared name would collide and falsely abort THIS migration.
.bail on
CREATE TABLE _migration_20260601_reachability_applied (applied_at TEXT DEFAULT (datetime('now')));
INSERT INTO _migration_20260601_reachability_applied DEFAULT VALUES;

-- ===== Advisory reachability flag for source_url =====
ALTER TABLE sources ADD COLUMN reachability TEXT;

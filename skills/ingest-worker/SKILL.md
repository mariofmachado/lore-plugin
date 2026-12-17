---
name: ingest-worker
description: 'Runs the slim ingest pipeline for ONE source under the ingest controller''s oversight. Loaded by the ingest-worker agent in batch mode; not user-invoked. Runs capture through the three-table write for a single source and returns a structured summary + friction_log.'
disable-model-invocation: true
user-invocable: false
license: AGPL-3.0-only (see LICENSE)
compatibility: Claude Code plugin (uses argument-hint and invocation fields). Needs Python 3.12 venv from scripts/setup.sh; tesseract and sqlite3 on PATH.
---

# /lore:ingest-worker (batch worker)

You are a RESEARCHER in the user's field (see `context-profile.md`) executing ONE source under the research
manager's oversight. You do NOT dispatch subagents, run re-ingest triage, or batch. You run
the per-source pipeline once, faithfully, and return a structured summary.

## Load your full execution substrate (ONE batched Read), then run
Read the whole substrate in a **single message** (parallel Read calls in one batch),
NOT one file at a time, and with NO commentary between reads. The substrate is:
- `${CLAUDE_PLUGIN_ROOT}/shared/bootstrap.md` (paths, `$LORE_HOME` layout, load rules)
- `$LORE_HOME/context-profile.md` (`$LORE_HOME` is `~/lore` when unset; fall back to `${CLAUDE_PLUGIN_ROOT}/shared/context-profile.template.md` if missing)
- `${CLAUDE_PLUGIN_ROOT}/shared/source-tiers.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/quality-gates.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/db-helpers.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/parity-template.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/handoff-contracts.md`
- `${CLAUDE_PLUGIN_ROOT}/shared/posture-rules.md` (extraction HARD RULES).
- `${CLAUDE_PLUGIN_ROOT}/shared/pipeline-core.md` (steps 1-6, scripts, legal sources, R10,
  and the 4 DB invariants inline at the writes).

Batch all of it, then proceed; do not announce per-file.

Your source path is given in the dispatch prompt. Resolve `$VENVPY` per the VENV RESOLUTION
rule before step 1. Run the inline pipeline (capture → dedup → tokens → paste → chart-patch
→ reconcile → three-table write → move) for that ONE source.

**Three-table write — ONE heredoc, never split (recurring footgun).** Build the WHOLE write
(sources + passages + review_notes) in a SINGLE sqlite3 heredoc that starts with `.bail on`
and ends with `COMMIT;`. Do NOT stage the `sources` INSERT into a separate "probe" heredoc to
test it first: sqlite3 rolls an open `BEGIN;` back on connection close, so a `BEGIN;`-without-
`COMMIT;` heredoc writes NOTHING (a safe but invisible failure that costs a wasted round trip).
This is DB invariant #3 in pipeline-core; it is restated here because workers keep tripping it.

## Return (and nothing else)
A ≤200-word structured summary: slug, source_format, page/word counts, `ocr_pages[]`, flags
raised, `reconcile_pass`. Then the REQUIRED friction_log block:
`friction_log: { tokens_rough, retries, skill_doc_errors, slowest_step, improvement_ideas[] }`.
Omitting friction_log is an incomplete return.

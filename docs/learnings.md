# Learnings

Friction and fixes from real runs, newest first. `/lore:ingest` returns a `friction_log`
per batch; durable lessons land here, and fixes that change the skill move into its
SKILL.md. Keep each entry to: what happened, what it taught, what it changed.

## 2026-12-17

- **Batch workers started without their instructions.** A skill with `disable-model-invocation: true`
  can't be preloaded into a subagent, so the worker's `skills: [ingest-worker]` silently loaded
  nothing and each worker searched the disk for its skill. Removed the flag; a spawn test now
  reports the skill preloaded.
- **Commands named like skills hide the skill.** `/lore:ingest` loaded a one-line command, and
  its request for the `ingest` skill was answered "already loaded". Removed `commands/`.
- **Runs must never edit the plugin.** The ingest skill told every run to update `docs/` and its
  own SKILL.md, which an update replaces. Run feedback now goes to `$LORE_HOME/lore-feedback.md`.

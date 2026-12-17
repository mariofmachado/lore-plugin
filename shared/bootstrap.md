# /lore: Bootstrap (load step every skill runs first)

Every `/lore:` skill's first action is to load this file, then load the five
interface-layer files listed below. This is the shared foundation: the business
lens, the quality bar, the data contract, and the formats that cross skill
boundaries. A skill that skips bootstrap is operating without the operator's context
and must not proceed.

## Load the interface layer (ONE batched Read call, then announce once)

Read all six files below in a **single message** (parallel Read tool calls in one
batch), NOT one at a time. Do NOT narrate between reads or summarize each file as it
lands — that one-at-a-time commentary is wasted tokens and the failure mode this
instruction exists to kill. Load the batch, then make ONE announcement (see "After
loading") and proceed. Order does not matter; they are reference, not a sequence.

- `$LORE_HOME/context-profile.md`: the business lens: ICP, positioning, house
  rules, standing pre-vetted sources. Frames every research judgment. If it does not
  exist, read `${CLAUDE_PLUGIN_ROOT}/shared/context-profile.template.md` instead and
  tell the user once to copy and fill it in.
- `${CLAUDE_PLUGIN_ROOT}/shared/source-tiers.md`: the source-tier hierarchy (T1/T2/T3)
  and how tier limits a claim's use.
- `${CLAUDE_PLUGIN_ROOT}/shared/quality-gates.md`: the single source of truth for
  the capture-fidelity gate, claim map, antagonistic review, trust certification,
  and the inference rule. Each skill runs only its phase's slice.
- `${CLAUDE_PLUGIN_ROOT}/shared/db-helpers.md`: the lore.db access contract
  (documented SQL patterns). All skills read/write/search through these patterns.
- `${CLAUDE_PLUGIN_ROOT}/shared/parity-template.md`: the full-fidelity source-copy
  format (ingest writes it; check and any synthesis work read it).
- `${CLAUDE_PLUGIN_ROOT}/shared/handoff-contracts.md`: what each skill writes and
  what the next one reads, including the one automated handoff.

## Path rules (do not violate)

- Use `${CLAUDE_PLUGIN_ROOT}` for everything inside the plugin. Never use relative
  `../` traversal: installed plugins cannot reference files outside the plugin root,
  so `../shared/...` breaks after install. `${CLAUDE_PLUGIN_ROOT}` is the plugin's
  absolute install directory.
- `${CLAUDE_PLUGIN_ROOT}` changes on plugin update. NEVER write persistent state
  there. All persistent state lives under `$LORE_HOME` (default `~/lore`).

## Live data targets (under `$LORE_HOME`, owned by the user, not the plugin)

`$LORE_HOME` is an environment variable (default `~/lore` when unset). Set it in your
Claude Code settings `env` block to put the corpus anywhere. Layout:

- **Config:** `$LORE_HOME/config.json` (`client_scopes`: the confidential client slugs;
  `web_fallback`: the readers the user chose for blocked web pages).
- **Context profile:** `$LORE_HOME/context-profile.md` (copied from the template).

- **lore.db:** `$LORE_HOME/lore.db` (overridable by
  `$LORE_DB` for scratch-copy tests; see `shared/db-helpers.md`).
- **Parity copies:** `$LORE_HOME/sources/<slug>.md` (flat;
  the db owns all classification, the folder encodes nothing but the file).
- **Original artifacts:** `$LORE_HOME/originals/<slug>.<ext>`
  (the PDF/image/scan an ingest was transcribed from; the verifiable pointer-back).

## After loading

Announce which skill is running and which phase slice of the quality gates it will
execute, then proceed to the skill's own phases.

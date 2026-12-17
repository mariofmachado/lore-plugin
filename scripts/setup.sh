#!/usr/bin/env bash
# Build (or repair) lore's Python environment. Idempotent: safe to re-run.
#
# The venv lives OUTSIDE the plugin folder so plugin updates don't wipe it, and
# outside synced folders (Dropbox/iCloud strip venv symlinks).
#   LORE_VENV  default: ~/.local/share/lore/venv
#   LORE_HOME  default: ~/lore   (your corpus: lore.db, sources/, originals/, checks/)
set -euo pipefail

PLUGIN_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LORE_VENV="${LORE_VENV:-$HOME/.local/share/lore/venv}"
LORE_HOME="${LORE_HOME:-$HOME/lore}"

say() { printf '\n==> %s\n' "$*"; }

# 1. Python 3.12 (the requirements pin targets it). Prefer uv if present.
say "Python env at $LORE_VENV"
if command -v uv >/dev/null 2>&1; then
  [ -x "$LORE_VENV/bin/python" ] || uv venv -q -p 3.12 "$LORE_VENV"
  uv pip install -q -p "$LORE_VENV/bin/python" -r "$PLUGIN_ROOT/requirements.txt"
else
  if [ ! -x "$LORE_VENV/bin/python" ]; then
    PY="$(command -v python3.12 || true)"
    if [ -z "$PY" ]; then
      echo "Python 3.12 not found. Install it (brew install python@3.12) or install uv (https://docs.astral.sh/uv/)." >&2
      exit 1
    fi
    "$PY" -m venv "$LORE_VENV"
  fi
  "$LORE_VENV/bin/python" -m pip install -q --upgrade pip
  "$LORE_VENV/bin/python" -m pip install -q -r "$PLUGIN_ROOT/requirements.txt"
fi

# 2. Headless Chromium for URL capture (lives outside the venv, ~500MB).
say "Installing Playwright Chromium"
"$LORE_VENV/bin/python" -m playwright install chromium \
  || echo "WARNING: Chromium download failed. PDF ingest still works; URL capture will not until this succeeds (re-run setup.sh)."

# 3. System tools the venv can't provide.
say "Checking system tools"
command -v tesseract >/dev/null && echo "tesseract: $(tesseract --version 2>&1 | head -1)" \
  || echo "WARNING: tesseract not found. Image-only PDF pages can't be OCR'd. macOS: brew install tesseract; Debian/Ubuntu: apt install tesseract-ocr"
command -v sqlite3 >/dev/null && echo "sqlite3: ok" \
  || echo "WARNING: sqlite3 CLI not found. macOS ships it; Debian/Ubuntu: apt install sqlite3"

# 4. Corpus folder + database (never overwrites an existing db).
say "Preparing corpus at $LORE_HOME"
mkdir -p "$LORE_HOME/sources" "$LORE_HOME/originals" "$LORE_HOME/checks"
if [ ! -f "$LORE_HOME/lore.db" ]; then
  "$LORE_VENV/bin/python" - "$PLUGIN_ROOT/shared/schema.sql" "$LORE_HOME/lore.db" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[2]); con.executescript(open(sys.argv[1]).read()); con.close()
print("created", sys.argv[2])
PY
else
  echo "lore.db exists; left untouched"
fi
[ -f "$LORE_HOME/config.json" ] || printf '{\n  "client_scopes": []\n}\n' > "$LORE_HOME/config.json"
[ -f "$LORE_HOME/context-profile.md" ] || cp "$PLUGIN_ROOT/shared/context-profile.template.md" "$LORE_HOME/context-profile.md"

# 5. Smoke test.
say "Smoke test"
"$LORE_VENV/bin/python" -c "import pymupdf4llm, trafilatura, playwright, lxml_html_clean, w3lib, slugify, pypdf; print('deps OK')"
"$LORE_VENV/bin/python" "$PLUGIN_ROOT/skills/ingest/scripts/verify_schema_match.py" "$LORE_HOME/lore.db" >/dev/null && echo "schema OK"

cat <<MSG

Done. Next:
  1. Edit $LORE_HOME/context-profile.md (your audience, house rules, standing sources).
  2. If LORE_HOME or LORE_VENV are not the defaults, add them to Claude Code settings:
       "env": { "LORE_HOME": "$LORE_HOME", "LORE_VENV": "$LORE_VENV" }
MSG

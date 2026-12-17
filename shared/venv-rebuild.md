# Rebuilding lore's Python environment

`scripts/setup.sh` is the recipe. It is idempotent: re-run it to create, repair or
update the venv. It never touches an existing `lore.db`.

## Where things live

- **Venv:** `$LORE_VENV` (default `~/.local/share/lore/venv`). Outside the plugin folder
  so plugin updates don't wipe it, and outside synced folders (Dropbox, iCloud) because
  sync tools strip the venv's interpreter symlinks.
- **Chromium:** Playwright's own cache (`~/Library/Caches/ms-playwright` on macOS,
  `~/.cache/ms-playwright` on Linux), about 500MB. pip cannot restore it; `setup.sh` runs
  `playwright install chromium`.

## Pins

`requirements.txt` pins every package for Python 3.12. Tested on macOS arm64 and Linux
arm64. `playwright==1.60.0` pairs with Chromium revision 1223; a different revision is a
JS-render fidelity risk worth noting.

To re-freeze after adding a dependency:

```bash
"$LORE_VENV/bin/python" -m pip freeze > requirements.txt
```

If a re-freeze pulls a different `pymupdf` / `pymupdf-layout` minor version, re-check
the chart-patch tables in `paste-pdf` output on a known PDF before trusting it.

## Smoke test

```bash
"$LORE_VENV/bin/python" -c "import pymupdf4llm, trafilatura, playwright, lxml_html_clean, w3lib, slugify, pypdf; print('deps OK')"
```

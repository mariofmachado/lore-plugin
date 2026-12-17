# lore

A citation-checked research corpus for Claude Code.

lore does two jobs:

- **`/lore:ingest`** captures a source (URL, PDF, or a folder of them) once, at full fidelity, into a SQLite index plus an optional markdown copy.
- **`/lore:check`** reads a draft, lists every claim in it, and matches each one to a saved passage. A number with nothing behind it is a hard stop, not a warning.

It was built for game monetization research (benchmarks, conversion rates, market reports). Nothing in it is game-specific except the examples.

## The one rule

**A number never travels without its scope.** Every figure is saved in the same passage as its denominator, population, geography, date and measurement setting. A bare "84%" is a mis-citation waiting to happen: it can drift onto a different mechanism, market or year and still look right. "84% of [what], among [whom], in [where], measured [how], as of [when]" can be checked.

## How it works

Everything lives under `$LORE_HOME` (default `~/lore`), never inside the plugin:

```
$LORE_HOME/
  lore.db              SQLite + FTS5 index: sources, passages, review notes
  sources/<slug>.md    parity copies (full-fidelity markdown of a source)
  originals/<slug>.*   the PDF/image a parity copy was made from
  checks/<date>--<slug>/   check ledgers and escalations
  config.json          confidential client slugs
  context-profile.md   your audience, house rules, standing sources
```

The database row is what gets searched. The parity copy is an archive you re-read when you need the full context.

## Parity copies: why, and the catch

**Why they exist.** A parity copy is a full markdown transcription of a source, made once. After that, every check against the source reads the saved copy instead of re-fetching the page or re-reading the PDF. On a 40-page, chart-heavy report you will cite twenty times, that saves a lot of tokens and time on every rerun. For PDFs that sit behind paywalls or may disappear, the copy is also the only reliable thing to re-read.

**The catch: faithful parity is hard.**

- **Charts are pixels.** Numbers plotted in a chart are not in the PDF's text layer. The model reads the chart image and patches a table under the prose. That visual read is the one step no script can verify.
- **OCR misreads.** Image-only pages fall back to tesseract. A garbled page can look plausible, so every OCR'd page is flagged for a human to check.
- **Coverage is not correctness.** The gates prove the copy is *complete* (no missing pages, no truncated text). They do not prove every digit is right.
- **A faithful copy can still be misread later.** Pulling the wrong figure out of a perfect transcription is still a mis-citation. That is why scope is welded into each passage at ingest.

**So lore doesn't make a copy of everything.** It makes one when either:

1. the original might not come back (paywalled, frozen, fragile), or
2. the numbers live in images (charts, table screenshots), even on a live web page.

A live, stable page you want one sentence from gets a database row and no copy. The next check re-reads the live page. File format is not the deciding factor.

## How PDFs are captured

1. **Mechanical paste first.** `pymupdf4llm` extracts layout-aware markdown with tables and page anchors. The model does not retype prose.
2. **OCR fallback** (tesseract) for image-only pages, each one flagged for human review.
3. **Native-text rescue** for pages the layout pass under-extracts, also flagged.
4. **Chart patch.** The model reads chart pages visually and adds tables with a Framing / Scope / Units / Footnote line. It never fills a value from general knowledge; it marks `[UNVERIFIED]` instead.
5. **Coverage gates.** A contiguous-gap check (no run of 3+ pages missing) and a clean-review word count taken from the original through a *different* extraction path. A gate whose baseline comes from the extraction it is checking can't catch that extraction failing.

## Known limitations

- Chart-patched values rest on one visual read. Spot-check chart-heavy sources by hand before citing them in anything high-stakes.
- The coverage gates count words, not numbers. A swapped digit on a native-text page is caught only by the two-pass weld test at extraction, not by a script.
- `check` certifies its ledger, not your document. Claim enumeration is model judgment; a claim it never listed was never checked.
- Recursive site crawls and cross-source synthesis reports are not built.
- Run ingest with the strongest model you have. An ingest error flows into every later check.

## Install

Requires Python 3.12 (or [uv](https://docs.astral.sh/uv/)), `tesseract`, and `sqlite3`.

```bash
# macOS
brew install python@3.12 tesseract

git clone https://github.com/mariofmachado/lore-plugin
bash lore-plugin/scripts/setup.sh
```

`setup.sh` builds the venv at `~/.local/share/lore/venv`, installs pinned dependencies and Playwright Chromium, creates `~/lore` with an empty database, and copies in a context-profile template. It is safe to re-run.

Then in Claude Code:

```
/plugin marketplace add mariofmachado/lore-plugin
/plugin install lore@lore-plugin
```

To keep your corpus somewhere else, set it in Claude Code settings:

```json
{ "env": { "LORE_HOME": "/path/to/corpus", "LORE_VENV": "/path/to/venv" } }
```

Keep the venv out of Dropbox, iCloud and OneDrive. Sync tools strip its symlinks. The corpus itself syncs fine.

## Configure

- **`context-profile.md`:** who your research serves, your IP boundary, banned punctuation, and the sources you trust by default. Every skill reads it first.
- **`config.json`:** confidential client slugs. A source tagged with one never shows up in a default check, only in a context that names that client.

```json
{ "client_scopes": ["acme-client"] }
```

## Use

```
/lore:ingest https://example.com/state-of-mobile-2026.pdf
/lore:ingest ~/Downloads/reports/
/lore:check what do we have on first-purchase conversion?
/lore:check drafts/blog-post.md
```

Ingest always pauses for your confirmation before it writes to the database.

## Tests

```bash
cd skills/ingest/scripts
for t in test_*.py; do "$HOME/.local/share/lore/venv/bin/python" "$t"; done
```

## Contributing

Issues and pull requests welcome. Keep changes focused on one skill per PR and run the
skill's evals (`evals.json`) by hand before submitting.

## License

AGPL-3.0. lore depends on PyMuPDF, which is AGPL-3.0 (or Artifex commercial). If you distribute a modified lore or run it as a network service, you must share your source under the same license.

# lore

A citation-checked research corpus for Claude Code.

lore does two jobs:

- **`/lore:ingest`** captures a source (URL, PDF, or a folder of them) once, at full fidelity, into a SQLite index plus an optional markdown copy.
- **`/lore:check`** reads a draft, lists every claim in it, and matches each one to a saved passage. A number with nothing behind it is a hard stop, not a warning.

It has two goals: accurate research, and fewer tokens spent getting there. You read a source in full once; later checks read the saved passage. It works for any field with sources to cite. You describe yours in one file, `context-profile.md`.

## Requirements

Install these first:

| What | Why |
|---|---|
| [Claude Code](https://code.claude.com/docs) | runs the plugin |
| Python 3.12, or [uv](https://docs.astral.sh/uv/) | the capture and check scripts |
| [Tesseract](https://tesseract-ocr.github.io/) | reads image-only PDF pages |
| `sqlite3` command-line tool | the corpus database (included with macOS) |
| About 1 GB of disk | Python packages, plus a headless Chromium for reading web pages |

`setup.sh` installs the Python packages and Chromium for you (see [Install](#install)). Tested on macOS and Linux; Windows is untested.

### Reading web pages

**Many sites block automated browsers, so plan on a second way to read the web.** This affects any AI tool, not just Claude. lore tries its own headless Chromium first. In a December 2026 check of 16 research and news sites, 9 couldn't be read that way, including PubMed, JAMA, NEJM, Reuters and Britannica.

The first time a page is blocked, lore asks which of these to use and saves your answer:

| Option | Cost | Good to know |
|---|---|---|
| Save the page as a PDF, or paste the text | Free | Nothing to install. Works on anything you can open |
| [Claude in Chrome](https://code.claude.com/docs/en/chrome) | Tokens | Reads pages in your own browser, including sites you subscribe to. Not available inside batch workers |
| [Firecrawl](https://www.firecrawl.dev/) | Credits; the free plan is limited | Returned text for 8 of the 9 blocked sites. lore never uses it unless you choose it |

**If a page can't be read at all, lore says so.** It marks the source "NOT AVAILABLE TO LORE", records why, and lists it in the summary. It doesn't fill the gap from memory.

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
    config.json          your settings
  ingest-log.md        skipped and deferred sources, metadata changes
  lore-feedback.md     problems lore hit while working, for you or the maintainers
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
- Some pages confuse the text extractor, which then returns a cookie banner or menu instead of the article. lore detects the mismatch on short extracts, saves the page's full visible text instead, and flags it so you can confirm the body is there. That copy includes menus.
- Legal status is only as good as the last check. lore records what it found and when; it doesn't monitor courts or legislatures, and it isn't legal advice.
- Recursive site crawls and cross-source synthesis reports are not built.
- Run ingest with the strongest model you have. An ingest error flows into every later check.

## What's next

- **Lower token cost.** Today the instructions alone use roughly 40,000 tokens per ingest and 23,000 per check, because every run loads every reference file. The goal is to load only what each path needs, with no loss of accuracy.
- **More real-world testing.** Tested in full Claude Code sessions: web pages, short PDFs (text and scanned), batch ingest, blocked pages, repeat sources, legal status and draft checks. Not yet: long chart-heavy PDFs, non-English sources, reading blocked pages through Chrome or Firecrawl, and Windows.

## Install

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

- **`context-profile.md`:** who your research serves, your IP boundary, optional house style, and the sources you trust by default. Every skill reads it first.
- **`config.json`:** confidential client slugs. A source tagged with one never shows up in a default check, only in a context that names that client. Also holds `web_fallback`, your choice for blocked pages: any of `"chrome"`, `"firecrawl"`, `"manual"`, in order.

```json
{ "client_scopes": ["acme-client"] }
```

  

## Legal sources

A ruling or statute keeps its text but can lose its force. For any source about the law, lore records a status (`active`, `pending`, `superseded` or `overturned`), the date it was checked, and the page that shows it.

`/lore:check` then stops a draft from stating overturned or superseded law as current, and warns when a status is pending, was never checked, or is more than 90 days old.

## Use

```
/lore:ingest https://example.com/annual-report-2026.pdf
/lore:ingest ~/Downloads/reports/
/lore:check what do we have on vaccine uptake in rural areas?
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

# lore:ingest — per-source pipeline (shared execution core)

## Contents

- The four DB invariants (INLINE — restated so a partial read cannot lose them)
- Dependencies (install once before first run; the scripts assume them present)
- Bundled scripts (call these; never re-implement their checks in prose)
- Pipeline (run in this exact order; the ordering IS the correctness guard)
  - 1. Capture (R1): mechanical text floor, BEFORE anything else
  - 2. Dedup + drift (R2): BEFORE transcription, so Opus tokens are never spent on a skip
  - 3. Token-budget gate (R7): a real STOP, not advisory
  - 4. Slug (R4) + paste into the parity copy + chart-patch: Gate A + extraction posture
  - 5. Source-identity check + claim map (Gate B) + raise review flags
  - 5b. Publication date: resolve `date_published` + precision (T10-T13)
  - 5c. Resolve source scope: client_scope + audience (fail-closed)
  - 6. Write lore.db (three-table, all-or-nothing) then MOVE the original
- R-LEGAL: optional refusal of primary legal/regulatory sources (OFF by default)
- R10: capture failure PAUSES, loudly and per-source


Loaded by BOTH the controller (single-file mode) and the ingest-worker (batch). Run the
steps in this EXACT order; the ordering IS the correctness guard. Posture HARD RULES live
in `posture-rules.md` (load it alongside this file). The lore.db write contract lives in
`db-helpers.md`; the parity-copy format in `parity-template.md` — load both before step 6.

## The four DB invariants (INLINE — restated so a partial read cannot lose them)

These four invariants live in `shared/db-helpers.md`, but they are restated here so a
partial read of the shared files can never lose them. They are not optional:

1. **Dedup BEFORE transcription** (step 2). Opus tokens are the expensive step; the
   new-vs-skip-vs-drift decision is resolved first, never after.
2. **Hash in place BEFORE the move** (step 2). The dedup hash is computed on the source
   where it sits; a binary is never moved before it has been hashed and committed.
3. **`.bail on` is the FIRST line of every write heredoc** (step 6). Without it the
   sqlite3 CLI keeps going after a statement error and COMMITs the rows that DID succeed,
   silently breaking all-or-nothing. With it, the first error rolls the whole tx back.
   COROLLARY: a heredoc that opens `BEGIN;` MUST end with `COMMIT;` in the SAME heredoc.
   sqlite3 rolls an open transaction back on connection close, so a `BEGIN;`-without-
   `COMMIT;` heredoc silently writes NOTHING (a safe failure, but an invisible one — verify
   with a post-write SELECT, never assume the insert landed). Do the whole three-table
   write (sources + passages + review_notes) in ONE heredoc ending in COMMIT; do not split
   the INSERTs across separate sqlite3 invocations.
4. **DB COMMIT, THEN move the original** (step 6). A filesystem move and a SQLite COMMIT
   are not one atomic operation; commit the three-table tx first, move second.

## Dependencies (install once before first run; the scripts assume them present)

All Python dependencies live in one venv built by `${CLAUDE_PLUGIN_ROOT}/scripts/setup.sh`
(Python 3.12, pinned `requirements.txt`, Playwright Chromium). `paste-pdf` needs
`pymupdf4llm`, which needs Python >= 3.10, so always invoke the scripts via `$VENVPY`.
System packages the venv cannot provide: `tesseract` (OCR for image-only PDF pages) and
the `sqlite3` CLI.

**VENV RESOLUTION (do this FIRST).** The Python environment lives OUTSIDE the plugin
directory, because a plugin update replaces `${CLAUDE_PLUGIN_ROOT}` and would wipe a venv
kept there. Resolve `$VENVPY` before the first source by checking, in order:
(1) `$LORE_VENV/bin/python` (default `~/.local/share/lore/venv`), then
(2) `${CLAUDE_PLUGIN_ROOT}/.venv/bin/python` (dev checkouts only). Use the first that exists
and EXPORT it as `$VENVPY` (and `${CLAUDE_PLUGIN_ROOT}/skills/ingest/scripts/` for the bundled
scripts) for the whole session. If neither exists, STOP and tell the user to run
`${CLAUDE_PLUGIN_ROOT}/scripts/setup.sh`.

**Preflight (run ONCE at the start of any ingest session, BEFORE the first source).**
Confirm `$VENVPY` exists, then run the one-line import check below. A venv can break
silently (a sync tool stripping its interpreter symlinks, or web deps never installed),
and that only surfaces mid-pipeline if unchecked. Keep the venv out of synced folders
(Dropbox, iCloud, OneDrive) for exactly this reason.

```
$VENVPY -c "import pymupdf4llm, trafilatura, playwright, lxml_html_clean, w3lib, slugify, pypdf; print('deps OK')"
```

If `$VENVPY` itself is "no such file or directory" or an import fails, re-run
`${CLAUDE_PLUGIN_ROOT}/scripts/setup.sh` (idempotent). PDF deps and web deps can fail
independently; the import line above tests both.

Once preflight returns `deps OK`, the venv is good for the rest of the session — treat that
as a once-per-session LATCH and do NOT re-run it before each source/batch (it is pure
waste). The only thing that invalidates the latch mid-session is the venv breaking under you
(a sync tool stripping symlinks), and that surfaces on its own as an
interpreter/import error on the very next `capture.py`/`ingest_validate.py` call. So: re-run
preflight ONLY if a capture or validate call fails with a "no such
file"/`ModuleNotFoundError`/import-style error; never defensively.

PDF text extraction is done by `pymupdf4llm` (in the `.venv`), which does layout-aware
markdown, GitHub tables, and correct reading order natively, with `tesseract` as the OCR
engine it shells to for image-only pages. If `TESSDATA_PREFIX` is unset, the script
defaults it to `/opt/homebrew/share/tessdata` (macOS Homebrew); set it yourself elsewhere. `pypdf` /
`pdftotext` are no longer on the paste path; `pypdf` stays only as the `tokens`
subcommand's text-extract fallback.

**License note:** `pymupdf4llm` and `pymupdf` are dual AGPL-3.0 / Artifex-Commercial,
which is why this plugin is AGPL-3.0. Anyone who distributes a modified lore, or serves
it over a network, must offer their source under the same license.

## Bundled scripts (call these; never re-implement their checks in prose)

Deterministic checks live in `${CLAUDE_PLUGIN_ROOT}/skills/ingest/scripts/`. The model
calls them and BRANCHES ON EXIT CODES; it does not eyeball what they decide. Use the
venv python (`${CLAUDE_PLUGIN_ROOT}/.venv/bin/python`, shown below as `$VENVPY`) for all
of these — it is REQUIRED for `paste-pdf` and harmless for the rest.

- `python3 .../scripts/capture.py url <url> --out <text> --html-out <html> [--ledger excluded.log.jsonl] [--title "<known title>"]`: R1
  render-only capture. If enabled in config, runs the R-LEGAL gate FIRST (before any render) and again on the
  post-redirect final URL. Exit 0 = faithful (text written to `--out`, the transcription +
  hash basis; stdout JSON carries the proposed `freshness_contract` + `date_snapshot`);
  exit 1 = capture failure (JSON `failure.category` is the R10 reason); exit 3 = R-LEGAL
  excluded (NO row, NO parity copy; appended to the exclusion ledger, handled
  outside lore, see R-LEGAL). A URL never auto-resolves to `frozen` (false-frozen is
  the dangerous direction): capture proposes `point_in_time` for live URLs and `frozen`
  only for archive hosts, and either way pauses for a one-key confirm.
- `$VENVPY .../scripts/ingest_validate.py paste-pdf <path> --sidecar <slug>.paste.json`:
  R1 PDF text floor. Native-first two-pass (`pymupdf4llm`); Pass 1 native, Pass 2 OCRs
  only empty pages. Emits `(pNN)`-anchored markdown in `paste`, plus `words_per_page[]`,
  `total_words`, `ocr_pages[]`, `empty_pages[]`. Exit 0 = paste ready; exit 1 = route to
  R10 (no text layer + OCR empty); exit 2 = usage/parse error. `--sidecar` writes the
  machine-authored `total_words` baseline reconcile's A.4 check reads (do NOT skip it).
- `$VENVPY .../scripts/ingest_validate.py hash <path> [--basis raw|text]`: R2 dedup key
  (raw sha256 for binaries; normalized-text sha256 + SimHash for web).
- `$VENVPY .../scripts/ingest_validate.py canonical-url <url>`: R2 dedup key (denylist
  param strip, www/port/fragment/dot-segment normalize). Store `source_url` unmodified;
  use the canonical form only as the dedup key.
- `$VENVPY .../scripts/ingest_validate.py find-source <url> [--db <path>]`: R2 lookup. Compares
  canonical forms on both sides and returns the matching rows.
- `$VENVPY .../scripts/ingest_validate.py slug <name>`: R4 slug (original<->parity share it).
- `$VENVPY .../scripts/ingest_validate.py reconcile <original> <parity.md> [--sidecar <p>] [--web-baseline-words N]`:
  Gate A coverage. For PDFs runs A.1 contiguous-gap (`(pNN)` anchors) + A.4 paste-landed
  (parity body words vs the sidecar baseline); non-zero exit on a gap or short paste.
  Sidecar defaults to `<parity>.paste.json`. **For a `re_mined` WEB source (non-PDF original
  that earned a parity file) pass `--web-baseline-words N`** = capture.py's emitted `word_count`
  (the rendered-text count); reconcile then runs the web A.4 (parity body ≥ 90% of N), no A.1.
  Scope: this gate is the coverage check for a web source that has a parity body to measure —
  i.e. the heavy `re_mined` path. It does NOT apply to `single_draw` (no-parity) sources, which
  skip reconcile entirely (see the LIGHTWEIGHT PATH below); there is no parity paste to verify,
  so "coverage" is not a question for them. When reconcile IS run on a `re_mined` web source and
  no `--web-baseline-words` is given, it fails closed (coverage cannot be verified) — that is the
  fix for the old silent pass, not a new requirement that every web source run web A.4. A missing
  `.pdf` original is exit 2 + JSON error (never a traceback).
- `$VENVPY .../scripts/ingest_validate.py clean-review <original.pdf> <parity.md> [--sidecar <p>]`:
  **A.6 independent-baseline coverage audit (MANDATORY on every PDF ingest; see step 4.6).** Re-reads
  the ORIGINAL via pymupdf `get_text` — a DIFFERENT code path from the paste — and fails closed when
  the parity body holds < `CLEAN_REVIEW_MIN_PCT` (85%) of that independent count. This is the gate
  A.4 cannot be: A.4's baseline is the paste's own sidecar, so a broken paste yields a broken target
  and A.4 passes. Exit 0 = pass, exit 1 = shortfall (JSON names the missing word count), exit 2 =
  usage / non-PDF. A FLOOR not a band (parity legitimately exceeds raw via chart-patch + structured
  fields). Also emits `paste_failure_fingerprint` when the sidecar is far below the independent read.
- `$VENVPY .../scripts/ingest_validate.py tokens <path> [--gate]`: R7 budget estimate. With
  `--gate` it enforces the 80k floor: exit 0 + `over_budget:false` (under), exit 1 +
  `over_budget:"soft"` (over -> STOP, `[proceed / defer]`), exit 1 + `over_budget:"unknown"`
  (no estimate, e.g. image-only PDF -> judge from page count). BRANCH ON the `over_budget`
  field, not the bare exit code. Without `--gate`, behavior is unchanged.
- `$VENVPY .../scripts/ingest_validate.py pubdate <path>`: publication-date fallback rung 2
  (PDF only). Reads `/CreationDate` -> JSON `{pdf_creation_date (ISO), pdf_mod_date,
  pdf_creation_date_raw, bounds_ok}`. `bounds_ok=false` means the date failed the T11 sanity
  bounds (future or <1990) and MUST NOT be stamped `pdf_metadata` — demote to ingestion
  fallback. Always exit 0 with JSON (or exit 2 for a missing path / non-pdf); never a
  traceback. A null `pdf_creation_date` also demotes.
- `$VENVPY .../scripts/ingest_validate.py source-url <pdf> [--ping]`: upstream-URL provenance.
  Extracts the originating URL from PDF XMP `dc:source` / the first http(s) `/URI` annotation;
  JSON `{source_url, source_url_origin (xmp|annotation|null), reachability}`. With `--ping`,
  one hardened HEAD probe (no redirects, private hosts blocked) records `live|gated|dead`;
  without it, `reachability:"unchecked"`. Exit 0 on parse (null URL is valid), exit 2 for a
  missing path / non-pdf. NEVER blocks ingest, reachability is advisory provenance only.
- `$VENVPY .../scripts/ingest_validate.py validate-scope [--client-scope <slug>] [--audience <a>]`:
  fail-closed scope gate. Exit 0 = valid (JSON carries the normalized `client_scope` +
  `audience`); exit 1 = an unrecognized slug/audience (do NOT write). Empty `--client-scope`
  = public; empty `--audience` defaults to `research`. The allowed-sets live in the script
  (ALLOWED_CLIENT_SCOPES / ALLOWED_AUDIENCES) — add a new client slug or audience THERE.
- `$VENVPY .../scripts/ingest_validate.py frontmatter-check <parity.md> [--original <pdf>]`:
  parity-completeness
  gate. Run AFTER the parity copy is on disk, BEFORE the step-6 write. Exit 0 = every required
  frontmatter field present + non-empty (`original_path` required UNLESS `source_format: web`)
  AND `date_published_precision` consistent; exit 1 = a problem -> FIX before the write. Exit 1
  has THREE shapes: a missing/empty required field (JSON `missing[]` names them), a
  precision/rung inconsistency (JSON `problems[]` names them) — `date_published_precision` is not
  a legal rung (`stated`/`pdf_metadata`/`ingestion_fallback`), or a year-only date (`YYYY` or its
  expanded `YYYY-01-01`) is labelled `pdf_metadata`, borrowing a finer rung than the stated date
  supplies — OR a malformed/contradicted `capture_reconciliation` tally (JSON `tally_problems[]`).
  Exit 2 = file missing, frontmatter not flat `key: value`, or an unreadable `--original`. The
  required-field set
  lives in the script (FRONTMATTER_REQUIRED) and is kept in sync with `shared/parity-template.md`.
  - The `capture_reconciliation` check keeps that tally WELL-FORMED (a countable number at the
    head of each component, so a guess cannot hide behind prose). It is not a coverage gate —
    coverage is owned by A.1 / A.4 / A.6. Any component you cannot count is declared
    `not-counted`: an honest `not-counted` is a value, an invented number is corruption.
    `sections`/`tables`/`figures` have no trustworthy machine baseline (`find_tables` returns
    167 "tables" on a slide deck and 1 on an academic paper), so they are hand counts or the
    sentinel. `pages` may not use the sentinel for a PDF; `pages: n/a (web)` is correct for web.
  - `--original <pdf>` is **OPTIONAL** and spot-checks the `pages:` count against the PDF. It is
    redundant with A.1, which already derives page coverage from the `(pNN)` anchors and catches
    a real truncation on its own. Skip it unless you specifically want the tally spot-checked.

## Pipeline (run in this exact order; the ordering IS the correctness guard)

### 1. Capture (R1): mechanical text floor, BEFORE anything else

The text floor is built by tools, with ZERO LLM page-reading. The model pastes the tool
output verbatim. This is what makes prose-drop and half-capture structurally impossible.

- **Local PDF / scan / whitepaper:** run `paste-pdf <path> --sidecar <slug>.paste.json`
  via the venv python. It returns native-first `(pNN)`-anchored markdown.
  - Exit 0: the `paste` field is the verbatim body of the parity copy (step 4). Note
    `ocr_pages[]` (pages that fell back to OCR) → each raises a `low_confidence` flag in
    step 5. The `total_words` baseline is persisted in the sidecar for reconcile's A.4.
    - **`reflow_suspect:true` (advisory):** the doc is a print-to-PDF of a scrolling page
      (1-2 pages, huge words/page). Paste the RAW verbatim floor; do NOT de-reflow it into a
      reading copy — a de-reflowed paste fails A.4.
    - **`preview_pdf_suspect:true` (advisory):** access-wall markers + a short body → likely a
      publisher "section snippets" PREVIEW, not full text. Confirm the RESULTS
      are physically present (grep the β/t/p / table payload) before treating it as a parity
      surface; if it is a preview, hunt the preprint / green-OA full text or stub it. Do NOT
      catalogue a half-paper as the source of truth.
    - **`rescued_pages[]` (PASS 3 native-text rescue) → each raises a `low_confidence` flag**,
      exactly like `ocr_pages[]`. These are pages where `to_markdown()` mis-classified the page's
      TEXT spans as images (emitting "picture ... intentionally omitted") and the rescue swapped in
      pymupdf's raw `get_text("text")`. The rescued prose is faithful, but it carries **NO markdown
      table/heading structure** — so any TABLE on a rescued page arrives as flat lines and its
      layout must be verified against the original before you rely on column alignment. Read
      `rescue_note` for the count and the warning. SHIPPED 2026-07-29 (found on a 28-page interim report: 25/28 pages,
      1,947 → 8,722 words); before it, that document paste-passed with ~77% of its text missing and
      every mechanical signal green — `ocr_pages: []`, `empty_pages: []`, exit 0. OCR is NOT the
      recovery for this failure (forced OCR returned FEWER words); the native text layer was always
      present and only the markdown converter failed.
  - Exit 1: no text layer and the OCR fallback was empty → go to the **R10 pause**; do
    NOT write a parity copy.
  - Exit 2: parse/usage error → fix the path/file; if the PDF is genuinely corrupt, R10.
  - **Do NOT read PDF pages visually to build the prose.** Visual reading is confined to
    the chart-patch (R2 / step 4) — chart-geometry values that are pixels, nothing else.
  - **Source URL (provenance):** run `source-url <path> --ping`. A PDF almost always came from
    somewhere fetchable, and a citation others can retrieve beats a (possibly renamed) local
    filename.
    - `source_url` found: that is the canonical citation; record `source_url_origin`. An
      `xmp` origin is trusted; an `annotation` origin (a weaker in-body-link guess, not an
      authored field) needs confirmation with the user before accepting it.
    - `source_url` null: ask the user for the originating URL. If they have none (a genuinely
      local-only doc), proceed with `source_url` NULL; the local artifact stands alone.
    - `reachability` is advisory ONLY: `gated`/`dead` NEVER blocks ingest. A gated URL is
      still the right citation (the local PDF is the verifiable artifact); the flag just
      records that a fetcher may hit an auth/email wall.
- **URL:** run the web cascade (R6), in order, stopping at the first that yields faithful
  text: (1) `capture.py url` (Playwright render + trafilatura); (2) the fallback reader(s) the user chose
  (`web_fallback` in the payload), for JS-heavy / bot-walled pages; (3) the user saves the page
  as a PDF (then `paste-pdf`) or pastes the text, the universal floor; (4) flag it NOT AVAILABLE
  TO LORE and go to R10. On a
  faithful capture the rendered main text becomes the pasted body.
  - **Thin-render signal:** if the exit-0 capture payload carries `thin_render_signal:true`,
    the render cleared the failure floors but is suspiciously thin (JS-rendered content that
    did not load, or a cookie banner extracted instead of the body; see `thin_render_reason`). When
    `used_visible_text:true`, `--out` holds the page's full visible text. Confirm the body is there,
    then paste it whole, menus included (trimming it would fail the A.4 coverage check). Escalate to cascade layer (2) before accepting it as the
    pasted body, rather than relying on judgment alone.
  - **Choosing a reader.** `web_fallback: null` means the user has never chosen. Ask once, then
    save the answer as a list, in order, under `web_fallback` in `$LORE_HOME/config.json` (keep the
    other keys). Never use Firecrawl unless it is on that list: it spends the user's credits.
    - `chrome`: Claude in Chrome reads the page in the user's own browser, including sites they
      subscribe to. No per-page charge, but the text passes through the model, so it costs
      tokens. Its text reader can return only part of a page (e.g. the first story on a section
      page): compare against the page's headings before accepting it.
    - `firecrawl`: needs an account; the free plan's credits are limited. Prefer the CLI
      (`firecrawl scrape <url> --only-main-content -o <file>`), which writes straight to disk.
      The key lives in Firecrawl's own config, never the repo/a doc.
    - `manual`: the user saves the page as a PDF or pastes the text. Free, nothing to install.
  - **`blocked` (HTTP 401/403/429) is not a paywall.** Many research sites refuse headless
    browsers on free pages. Never record a source as paywalled from this signal alone.
  - **In batch mode** the worker cannot ask and has no browser or MCP tools. It may use the
    Firecrawl CLI if `firecrawl` is on the list; otherwise it returns the source as blocked and
    the controller handles it.
  - **NOT AVAILABLE TO LORE.** When every chosen reader and the manual route fail or the user
    declines, say so in plain words, with the title, URL and what was tried. Write a
    `source_stubs` row whose `notes` start with `NOT AVAILABLE TO LORE:` and the reason. Never
    fill the gap from memory or from a search snippet. List every such source in the closing
    summary so the user can see what the research is missing.
  - **Paywalled academic paper (the practical short-circuit):** when `capture.py` and one try of the chosen reader fail (403, render timeout, abstract-only body), do NOT grind through
    render layers that will keep 403-ing. Firecrawl IS an active cascade layer (2) for page
    TEXT / JS-render recovery (it has recovered JS-heavy pages), but it does NOT retrieve a
    Cloudflare/session-gated BINARY PDF — Firecrawl-scrape on a gated PDF URL returns the rendered
    abstract HTML, never the file. So for a gated PDF binary, Firecrawl is NOT the layer; that
    case falls straight to manual fetch (layer 3). The path that actually terminates: (a) try secondary free-PDF routes ONCE each
    (SSRN/arXiv preprint, ResearchGate, author homepage) — most 403 or have no download link;
    (b) if none yield a faithful full-text PDF, confirm the citation metadata (full author list,
    venue, volume/issue/pages, DOI, publication date, abstract-level findings + scope caveats)
    via WebFetch/WebSearch; (c) register a `source_stubs` row with that metadata + a promote path,
    rather than fabricating a parity copy from a partial abstract. A stub is a known-but-uncaptured
    citation, not a failure. NEVER world-knowledge-fill a parity body for a paper you could not
    capture.
  - **Live-page false-failure recovery (observed 2026-06-05, 3 distinct cases).** `capture.py`
    can report `no_response` / thin / chrome-only on a page that is actually fully present in the
    HTTP response — the Playwright render, not the content, failed. Before escalating or stubbing
    a live HTTP-200 URL, try these in order (each is verbatim transcription, NOT inference):
    (a) **Static-HTML trafilatura** — `curl` the URL and run trafilatura on the raw HTML.
    Analytics-heavy pages that time out Playwright's `networkidle` (30s) extract cleanly from
    the static document. (b) **Embedded-JSON / data-attribute
    fallback** — when the rendered DOM is chrome-only with NO `thin_render_signal`, the body may
    live in a hydration blob (e.g. React JSON in a `data-*` attribute). Grep the raw HTML
    for the content offset, parse the JSON, and render its markup (e.g. BBCode → markdown)
    verbatim. (c) **JSON-LD `datePublished`** — `date_published` is reliably available in the
    page's `<script type="application/ld+json">` block; prefer it over
    a visible-text date guess. These three are de-facto cascade layers between `capture.py` and the
    manual-paste floor.
    - **SHIPPED 2026-06-15: capture.py now EMITS the metadata (c) hand-greps.** A successful
      `capture.py url` payload carries `date_published_candidate`, `date_modified`, `og_title`,
      and `jsonld_headline` (JSON-LD first, OpenGraph `article:published_time` / `og:title`
      fallback). Use these as the LEAD for 5b (date) and the Gate B title instead of hand-grepping
      the raw HTML. They are CANDIDATES, not the catalogue value — resolve each against the live
      source ("dates are leads, not facts") before it enters the corpus. In particular `og_title`
      is publisher metadata and can differ from the visible headline (SEO truncation, "Title |
      Site" templating); the Gate B title is the VISIBLE headline confirmed two-pass, with og_title
      only as the pointer to it — never the verbatim value by itself. Still pending fold-in: the
      (a) static-trafilatura and (b) embedded-JSON body recoveries, and the thin-render heuristic
      firing on a bare language-selector / nav list, not only on word-count.
- **Spreadsheet (CSV/XLSX):** sheet/row coverage is deferred this cycle; capture the text
  and flag for manual review.
- A capture is PASS only if it is faithful AND complete. The mechanical paste guarantees
  completeness by construction (the tool reads the whole document); the model's job is
  not to re-judge completeness but to paste without truncating. Record `source_format`
  (`web | pdf | scanned-image | spreadsheet | whitepaper`).
  - **Judge completeness against the FULL captured artifact, never a preview window.** A
    `head -c` / `head -n` peek answers "did anything come back," NEVER "is the capture
    complete." Before concluding a value is ABSENT from a capture, grep the WHOLE captured
    text for the expected payload — do not infer absence from the first few KB. (Seen in
    practice: a 17KB store-page scrape was read at `head -c 2500`, the price table looked
    missing, and a hand-entry plan was nearly built on data that was in the capture all
    along, 14KB further down.) This is operator reading discipline, not a tool:
    there is no mechanical guard for sub-page absence (an `--expect` token check was
    considered and rejected — the operator cannot name the missing value until after
    inspecting the capture, too late to supply it). Read to the end, or grep the file.

### 2. Dedup + drift (R2): BEFORE transcription, so Opus tokens are never spent on a skip

1. `find-source <url>` -> rows already ingested from this URL. For a binary, the path is the identity.
2. `hash <captured-text-or-file>` (`--basis text` for web, `--basis raw` for binaries).
3. Compare `content_hash` with the rows from 1, per db-helpers "Dedup lookup":
   > A captured PDF now carries a real `source_url` (step 1), so it participates in this
   > `(source_url, content_hash)` lookup exactly like a web URL: re-ingesting the same upstream
   > URL as a PDF can dedup-match a prior web capture of it (cross-format dedup, intended).
   - no row -> NEW, continue to step 3.
   - **row found (already ingested), ANY content_hash -> enter TRIAGE (controller-only), do NOT
     blindly SKIP and do NOT blindly overwrite.** A re-pointed `/lore:ingest` at a known
     source is a deliberate "re-examine this" signal; triage is the safe entry point.
   - different `content_hash` -> ALSO note SimHash Hamming distance for the triage decision:
     <=3-4 bits = residual volatility (same doc, audit-only path); larger = real drift ->
     triage may offer a dated version (source-update case, versioning DEFERRED).
   Only a NEW source proceeds straight to transcription; a found source goes through triage.

> Re-ingest triage (2b) is a controller-only operation; a worker never re-ingests — see the
> controller skill. A worker handed an already-ingested source dedup-SKIPs and returns that
> in its summary; it does not run the destructive re-extraction path.

### 3. Token-budget gate (R7): a real STOP, not advisory

Run `tokens <captured-text-or-file> --gate` on the artifact about to be transcribed:
- **PDF / local file:** gate the original path.
- **URL:** gate the rendered-text file capture.py wrote to `--out` (e.g. `rendered.txt`).
  This is the ONLY budget check on the web path; capture.py does not estimate tokens itself.

BRANCH ON THE JSON `over_budget` FIELD, not the bare exit code (exit 1 is overloaded with the
script's usage-error contract, so the field is the reliable signal):
- `over_budget == false` -> under the 80k floor; proceed to transcription.
- `over_budget == "soft"` -> over the floor. STOP and present the estimate + `[proceed / defer]`.
  "Proceed" is a deliberate human override (transcription fidelity degrades past ~80k, so
  confirm it is worth it). "Defer" parks the source in the session ingest-log, no row written.
  There is NO "split" tool action: splitting a source is a manual step the user takes outside the
  tool (chop the file, re-ingest the parts as separate sources).
- `over_budget == "unknown"` -> the estimate was unavailable (image-only PDF with no text
  layer). STOP and judge the budget from the page count + a visual read before proceeding.

In folder mode, stop the run before the cumulative budget would force a degraded pass.

### 4. Slug (R4) + paste into the parity copy + chart-patch: Gate A + extraction posture

> **BRANCH on `capture_mode` (set by the SURVEY, step in SKILL.md). The signal is a re-mine
> JUDGMENT, never the format.** `capture_mode == single_draw` (one stat you take once) takes the
> LIGHTWEIGHT PATH below and SKIPS this whole heavy step 4 (no parity paste, no chart-patch, no
> reconcile). `capture_mode == re_mined` (figure-dense, cited many ways — a PDF *or* a dense web
> page full of charts) takes the heavy path 1-5 below, unchanged. Do NOT branch on
> `source_format`: a JS-heavy figure-dense web page is `re_mined`/heavy; a one-stat blog is
> `single_draw`/light. Same format, opposite weight.
>
> **LIGHTWEIGHT PATH (`capture_mode == single_draw`) — replaces steps 4 and the reconcile in 4.5:**
> - NO parity file is written. `parity_file_path` stays NULL on the row (schema allows it since
>   the 2026-06-06 nullable migration).
> - NO chart-patch, NO `reconcile` (there is no mechanical paste to verify coverage against).
> - **Weld-test capture, under the two-pass rule (`posture-rules.md`).** Apply the per-stat WELD
>   TEST: could this number be lifted onto a different mechanism/population/time-window without the
>   sentence objecting? Yes (severable) -> FETCH the source and copy the qualifying sentence
>   VERBATIM. No (already locked) -> write it. Either way the captured stat is confirmed by TWO
>   MATCHING reads (text rule) before it is written; a mismatch is stop-and-resolve, not pick-one.
> - **Drop, don't weld: a figure that will not trace to a faithful source gets DROPPED or
>   down-scoped, NEVER welded to the closest-looking candidate.** When a lead does not resolve,
>   the failure mode is grabbing a source that *almost* says it. "We could not source this; cite
>   the defensible figure and drop the rest" is a complete, honest answer — and usually a stronger
>   citation than the vague range it replaces. Retiring an unsourceable number is doing the job,
>   not failing it. (Example: the upper bound of a "13-28%" range has no source. Drop it and
>   cite the corroborated 13%; do not weld the 28% to a source that only comes close.) Same family as the channel axis above — both are
>   extensions of "the scoped claim is the unit of truth."
> - The verbatim, scope-welded stat goes into ONE `passages.snippet` (the scope —
>   denominator/population/geography/as-of-date/**measurement-setting** — physically in the same
>   clause as the number). **Measurement setting is a scope axis co-equal with the others:** in
>   what context was this measured — in-person vs online, lab vs field, one site vs many,
>   peak vs typical period? A figure can survive two-pass, carry a clean methodology, and STILL
>   be a mis-citation if the channel is wrong. (Example: a preferred-payment abandonment figure that was
>   real, well-scoped, two-pass-clean — and dropped, because it was measured in-person/local-business
>   while the claim it was being welded to lived in online checkout. Right number, wrong setting.)
>   The **weld test above (human judgment) is the verification floor** for single_draw, relocated
>   from a parity file into that capture step — NOT the step-6 script gate. The step-6
>   `frontmatter-check --capture-mode single_draw` confirms required fields are present, a scope
>   TOKEN is present in the snippet, and `date_published_precision` is consistent (legal rung; no
>   year-only date borrowing `pdf_metadata`) — but it is a fail-closed presence floor; it emits
>   `weld: "unverified"` and CANNOT prove the number is inseparable from its scope (the 84% case
>   would pass it). A precision/rung failure exits 1 with `problems[]`; a missing field with
>   `missing[]`. Do not let exit 0 on that gate substitute for running the weld test here. Exactly ONE `passages` row, NOT the 17-23
>   granularity target — `posture-rules.md` carves single_draw out of that rule.
> - **Attribution is a scope axis for client-internal / claim-maker sources (2026-06-10):** a
>   claim from a client's internal doc (roadmap, deck, memo) is evidence of what the CLIENT
>   believes or plans, not of the world — weld the owner into the snippet ("per Acme's internal
>   roadmap, 2026-xx") so a future search can never lift it as market fact. And when the operator
>   KNOWS the claim is wrong or incomplete (for example, a deck that
>   undercounts something you have verified), weld the correction into the SAME snippet — `[DISPUTED: <correct finding> — see
>   <source>]` — and raise a `disputed` review_notes flag. Two-pass verifies what the source
>   SAYS, not that it is RIGHT; the disputed-weld is the only channel for operator knowledge the
>   gates can't produce. Do not skip the wrong claim instead — "the client publishes an incorrect
>   count" is itself a finding.
> - Raise any `review_notes` flag the stat warrants (bias/derivation/staleness/disputed — e.g.
>   "derived, not measured"; "stale, 2021 proxy").
> - Then go straight to step 5b (date_published — MANDATORY, the time-series spine), 5c (scope),
>   and the step-6 write. The step-6 gate is `capture_mode`-aware (see step 6).
> - a web-research agent (for example `ce-web-researcher` from the compound-engineering plugin) is the LOOKUP FRONT-DOOR that resolves
>   publisher+number+reachability; do NOT catalogue ITS summary as the snippet (compression strips
>   scope — the 84% failure mode). The verbatim weld fetch above is a separate step.

1. `slug <title-or-filename>` -> the slug the parity copy AND the original will share.
   The sidecar is `<slug>.paste.json` next to the parity file.
2. **Paste verbatim.** Write the `paste` body (from step 1) into
   `$LORE_HOME/sources/<slug>.md` per `parity-template.md`, keeping the `(pNN)` page
   anchors. This is the prose floor: full text, source order, tables already as markdown,
   reading order already correct. Do NOT re-type or summarize it. Keep the source's own
   punctuation. `has_inference=0` on every passage.
3. **Chart-patch (R2) — the ONLY extraction judgment.** For each chart whose data is
   plotted as pixels (e.g. bar heights with no data labels), visually read that
   page and patch a chart table BENEATH the pasted prose that references it, with the
   mandatory Framing/Scope/Units/Footnote line (parity-template figure rule). Follow the
   prose-first posture rules: body-text numbers are facts (never re-flag them); use the
   recovery order (caption → adjacent table → pasted prose) before `[UNVERIFIED]`; never
   fill from world-knowledge. The Read tool caps PDF reads at 20 pages/call — locate the
   chart page by its `(pNN)` anchor and read that range.
4. Extract the structured comparable fields (sample, population, findings WITH
   qualifiers, limitations) into the parity copy BEFORE any synthesis happens anywhere.
5. Run `reconcile <original> <parity.md>` (sidecar defaults to `<parity>.paste.json`); a
   non-zero exit means a coverage failure. Fix and re-run; do not proceed on a mismatch.
   For PDFs reconcile now runs TWO checks: **A.1 contiguous-gap** (a run of >=3 claimed
   pages with no `(pNN)` anchor — catches a half-captured document) and **A.4 paste-landed**
   (parity body words < 90% of the sidecar `total_words` baseline — catches a truncated or
   un-pasted floor). These are objective completeness guards on the mechanical paste; the
   figure-by-figure chart-patch correctness check is still the model's job at Gate B.
6. **Run A.6 CLEAN REVIEW — MANDATORY on every PDF ingest, and it is NOT optional because
   A.4 passed.**
   `$VENVPY .../scripts/ingest_validate.py clean-review <original> <parity.md>`
   Exit 0 = pass; exit 1 = coverage shortfall (FIX before the step-6 write); exit 2 = usage.

   **Why this exists and why A.4 cannot replace it.** A.4's baseline is the paste-pdf sidecar —
   a number written BY the same paste that may have failed. When the paste under-extracts, the
   sidecar records the LOSS as the target and **A.4 passes a self-consistent lie**. Proven
   2026-07-29: a 28-page interim report's paste captured 1,947 of 8,380 words (~77% missing) and A.4 could
   not have caught it, because the broken number WAS the baseline. **A cached or derived baseline
   can never audit the extraction that produced it.**

   A.6 re-derives the word count from the ORIGINAL through a DIFFERENT code path (pymupdf
   `get_text`, never `pymupdf4llm.to_markdown`), so the baseline cannot inherit the paste's blind
   spot. **That is what "clean review" means: a fresh read of the source, not the cached
   version.** Any future coverage gate must obey the same rule — if its baseline traces back to
   the artifact being checked, it is not a check.

   **Directionality (deliberate):** A.6 is a FLOOR, not a band. A parity copy legitimately
   EXCEEDS the raw count because the model adds chart-patch tables and the structured-fields
   section on top of the paste (real corpus ratios reach 1611% on chart-dense sources). Only the
   shortfall direction is a defect.

   **`paste_failure_fingerprint` in the payload:** emitted when the sidecar baseline sits far
   below the independent read. That is the paste-failure signature itself, and it is reported
   even when the parity body clears the floor — treat it as "re-run paste-pdf and rebuild the
   body," not as a pass.

   **Audit the existing corpus too.** Run `clean-review` across every PDF source with a
   parity copy after any change to the paste path; a source below the floor needs a
   re-ingest. In the author's corpus one of 25 PDFs (a widely cited industry report) failed
   at 53%, and it was the very source the posture docs used as their granularity exemplar.

### 5. Source-identity check + claim map (Gate B) + raise review flags

**Source-identity check FIRST (guards the DOI/wrong-paper misdirection failure).** Ingest
captures whatever URL/path it is handed; nothing upstream guarantees it is the intended
source. Confirm the captured artifact IS what it claims to be: the title/author/year in
the parity frontmatter match the rendered content, and any DOI/identifier in the source
resolves to that same work. If it confirms, proceed. If it CANNOT be confirmed at ingest
(no DOI present, title mismatch, ambiguous landing page), do NOT silently certify it: raise
ONE `review_notes` row with `flag_type=source_identity`, anchor = where the mismatch is,
note = what could not be confirmed. This is a transcription-time check, not synthesis.

Then run the 6-point claim map on EVERY quantitative figure (number present, denominator
matches, direction, attributed title verbatim, qualifiers, scope preserved; +figure
framing for `has_table=1`). For anything that cannot be fully verified at ingest, do NOT
drop it and do NOT assert it: keep it in the parity copy tagged `[UNVERIFIED]` /
`[APPROX FROM FIGURE]`, and record ONE `review_notes` row per flag (`flag_type` in
`unverified | approx_from_figure | low_confidence | figure_framing | source_identity |
disputed` — `disputed` is the operator-knowledge correction flag, 2026-06-10 decision,
see step 4's attribution/disputed-weld rule), with the `anchor` and a one-line `note`).
These rows are the user's review to-do list (R3).

**The worklist is an UNTRUSTED source too (queue-reconcile).** When a source comes off a
to-do list / citation ledger / queue, that list's parenthetical claim, date, and
attribution are UNVERIFIED METADATA copied from the *citing* document — they routinely
carry the citing doc's drift. Do NOT transcribe them into the parity frontmatter as fact.
Verify each against the CAPTURED PRIMARY and reconcile: if the queue's stated year, figure,
or "per [authority]" disagrees with what the rendered source actually says, CORRECT the
parity copy to the source and add a one-line ingest flag noting the queue was wrong (and
how). This is exactly the check that, in practice, catches most queue defects — a wrong
publication year, a recovery-rate that is really a match-rate, an attribution that the page
never actually makes. Treat agreement as the thing to confirm, not assume.

**Attribution-chain check (point 4 extended).** "Attributed title verbatim" is not enough
for a claim of the form *"X%, per [named authority/study]"*. Verify the chain RESOLVES: does
the captured page actually name that authority for that number, and (when reachable) does the
authority actually state X? Two distinct failure modes, both seen in practice:
(a) the citing page makes the claim but NEVER names the authority the queue attributed it to
(the authority was added downstream); (b) the authority named a DIFFERENT metric that got
reshaped en route. If the chain breaks at either link, do NOT certify the attribution: tag
the figure `[UNVERIFIED]`, raise a `review_notes` flag, and if the primary is the thing being
sought, register it as a `source_stubs` row recording the break (never as an `ingested`
"primary" that does not actually contain the number). Cite a broken-chain figure only as
"a [citing-vendor]-stated, uncited figure," never as "[authority]: X."

**Common mis-attribution lexicon (conflations to catch fast).** A figure can be numerically
"present" yet semantically the WRONG metric. The recurring swaps to suspect whenever a
percentage feels too clean or too convenient:
- **trust-stat vs transaction-failure:** "% who don't trust passwords" reframed as "% who
  fail to complete transactions" (same number, different metric).
- **match-rate vs recovery/conversion-rate:** "% of anonymous visitors matched to a registry"
  reframed as "% of revenue/customers recovered".
- **traffic-share vs conversion-share:** "% of visits that are mobile" reframed as "% of
  sales/conversions from mobile."
- **install/adoption vs active-use:** "% who installed/diverted once" reframed as "% who use
  it".
When the source's own wording for a number differs from the queue's label for it, the
SOURCE's wording wins and the difference is a flag, not a rounding detail.

**Mandatory OCR flag:** every page in `paste-pdf`'s `ocr_pages[]` (pages that fell back
to OCR in Pass 2) MUST raise one `low_confidence` `review_notes` row anchored to that
page. The word-count floor catches an empty OCR result; this flag catches a
plausible-but-garbled one, so a human eyes every OCR'd page. This is not optional.

**NEAR-MISS pages are a SPOT-CHECK, not a flag (2026-07-29 decision).** `paste-pdf`'s
`near_miss_pages[]` lists pages that extracted below `PASTE_RESCUE_NEAR_MISS` (80%) of their raw
text but above the rescue cut, so they were NOT swapped. Handle them like this:
- **READ those pages against the original during the normal Gate B pass.** The payload's
  `near_miss_note` names them.
- **Raise a `review_notes` flag ONLY if content is actually missing.** A near-miss is a
  SUSPICION, not a finding — flagging every one mechanically would have put 16 rows on one
  report on top of 14 rescue flags, burying real findings under noise. The review queue is the user's
  to-do list; padding it with unexamined suspicions degrades it.
- **Do NOT skip the read because no flag results.** "Checked, nothing missing" is the expected
  outcome and is exactly what makes the no-flag case trustworthy. Silent skipping is the failure
  mode this rule exists to prevent: say "spot-checked pages
  X, Y — complete" in the ingest log so a later reader can tell a clean check from an absent one.

**Mandatory RESCUE flag (PASS 3, same standing as the OCR flag):** every page in
`paste-pdf`'s `rescued_pages[]` MUST raise one `low_confidence` `review_notes` row anchored to
that page. Rationale differs from OCR: the rescued TEXT is faithful native text (not a garble
risk), but it arrives WITHOUT `to_markdown`'s table/heading markup, so a table on a rescued page
is flat lines whose column alignment no gate has verified. The flag is what puts a human eye on
that structure. When MANY pages are rescued, one flag per page is noise — raise a single
`low_confidence` flag naming the count and page list, plus one `figure_framing` flag for any
rescued page carrying a table whose layout you tabulated by hand. Do NOT let a rescued table's
flat-line form silently become the parity copy's authoritative table structure.

### 5b. Publication date: resolve `date_published` + precision (T10-T13)

`date_published` answers "how recent is this source", DISTINCT from `date_of_data`
(collection date — leave it UNTOUCHED, T12) and `ingested_at` (capture time). Resolve it by
the precision-marked fallback chain and store BOTH `date_published` and
`date_published_precision` in the step-6 write. The precision marker is the mechanism that
keeps an unknown date from being laundered as recent (T13).

Fallback chain (take the FIRST rung that passes the T11 bounds):
1. **Stated title-page / document publish date**, prose-extracted from the parity copy you
   just read (e.g. "Published Oct 16, 2025", "report published 2023"). Bind it to the T11
   bounds before stamping. -> `precision='stated'`.
   - **Year-only stated date rule.** When the document states only a year (e.g. "© 2023",
     "report published 2023"), that year IS a stated date and outranks any weaker rung. Store
     `YYYY-01-01` in the db (sortable) with `precision='stated'`; write `"YYYY"` (year-only) in
     the parity frontmatter. NEVER let a higher-precision value from rung 2 (PDF `/CreationDate`,
     `precision='pdf_metadata'`) supply the month/day the stated year does not — that is a
     demotion of a stronger rung and corrupts recency ranking. Frontmatter and db MUST agree on
     both the value (`"2023"` ↔ `2023-01-01`) and the rung (`stated`).
2. **PDF `/CreationDate`** (PDF originals only): run `pubdate <original>`. Use
   `pdf_creation_date` ONLY if `bounds_ok=true`. -> `precision='pdf_metadata'`. Web sources
   skip this rung. Note `/CreationDate` can be a later re-export (a download date can
   overwrite it), which is exactly why this is a WEAKER precision than `stated`.
3. **`ingested_at`** as the explicit last-resort fallback. -> `precision='ingestion_fallback'`.

**T11 sanity bounds are a HARD gate, not advisory.** The rung-1 stated date is
model-prose-extracted, i.e. FORGEABLE; the bounds are the machine-verified evidence that
binds it. A date in the FUTURE (> today + 1 day) is REJECTED for either rung and FALLS
THROUGH to the next. Rung 2 also rejects anything before 1990, because PDF metadata cannot
predate PDF; `pubdate`'s `bounds_ok` enforces both. A STATED date has no lower bound: an 1854
report or a 1971 paper keeps its printed date. Apply the future test to a rung-1 date yourself. Fail-closed: an undeterminable/unparseable date is a
failure (demote), never a silent guess. The only honest "recent-unknown" outcome is
`ingestion_fallback`.

### 5c. Resolve source scope: client_scope + audience (fail-closed)

Two orthogonal scope axes are resolved before the write. The skill PROPOSES from a
heuristic and pauses for a one-key confirm; it NEVER auto-commits a non-default value.

**client_scope (confidentiality, NULL = public):**
- Propose a slug if the original path/filename contains a configured client slug, `client-`, or `internal`,
  OR the user flags NDA context. Otherwise propose public (NULL). NEVER auto-infer the slug —
  always confirm.

**audience (purpose, NULL = research):**
- **A folder path is NOT an audience signal.** Published vendor newsletters, analyst posts and
  industry reports propose **public + `marketing`** by default (vendor/practitioner published
  content is citable), NOT `internal-ops`, even when they sit in an internal-looking folder.
  Judge audience from the source's CONTENT, never from the folder it was dropped in. WHY this is the default: `internal-ops` is explicit-pull-only (out of the default citable
  corpus), so mis-proposing it on a public analyst source silently makes a citable
  number un-citable in client docs and blog posts — a quiet scope bug.
- Propose `internal-ops` ONLY on a genuine CONTENT signal that the source is the operator's own
  internal knowledge (an ops playbook, internal strategy notes) or a confidential document. The folder path alone is never the
  signal; the content is.
- Competitor + "audit"/"teardown" in the title -> propose `competitive-intel`.
- Source tied to a blog/content task, OR a vendor/analyst/newsletter market-intel post -> propose `marketing`.
- Otherwise -> propose `research` (the default).

**Combined confirm (prompt-fatigue guard).** When the freshness, client_scope, and audience
proposals are all unambiguous, present ONE confirm block, e.g.:
`Proposed: audience=internal-ops, client_scope=public, freshness=point_in_time. Confirm all? [y / edit]`
Split into individual prompts only when a heuristic is uncertain.

**Validate fail-closed before the write.** Run
`validate-scope --client-scope <slug-or-empty> --audience <a-or-empty>`. Exit 1 (unknown
value) is a HARD STOP — fix the value, never write an unrecognized scope. The capture
output (parity copy + passages) is IDENTICAL regardless of audience: audience is a tag on a
faithfully captured source, never a capture shortcut.

### 6. Write lore.db (three-table, all-or-nothing) then MOVE the original

Per db-helpers "Write: ingest a source (THREE tables)":
1. Parity file is already on disk (step 4).
2. ONE transaction (heredoc MUST start with `.bail on`, or a mid-transaction error leaves
   orphaned rows instead of rolling back, per db-helpers): insert `sources` (status
   `ingested`, content_hash/hash_basis/simhash, `date_published` + `date_published_precision`
   from step 5b, the `source_url` + `reachability` from step 1 (a PDF's source_url is its
   upstream URL, not NULL when one was found), `original_path` NULL, and `client_scope` +
   `audience` from step 5c (both
   already validated fail-closed by `validate-scope`; an unknown value never reaches this
   write)), then all `passages`, then all `review_notes`. COMMIT.
   Validate `status` against the allowed set (`ingested|verified|quality_passed|reingesting`)
   before the write; an unknown status is a hard error (fail-closed), never persisted.
3. ONLY after COMMIT: move (never copy, never delete) the local original to
   `$LORE_HOME/originals/<slug>.<ext>` and `UPDATE sources SET original_path`. A
   filesystem move and a SQLite commit are NOT one atomic operation; this ordering is the
   guard. If the move fails, leave `original_path` NULL + flag for manual repair (the
   ingest is still valid; the parity copy is the truth). On transaction rollback, leave
   the original UNMOVED so a re-run is idempotent (step 2 dedup skips the committed ones).

A skill NEVER sets `status='quality_passed'` (Gate E). Ingest writes only `ingested`.

Before the three-table write, run the completeness gate fail-closed. **The validation TARGET
depends on `capture_mode` — the gate is never skipped, only re-pointed:**

- **`re_mined` (parity file exists):** run the file-based gate
  `$VENVPY .../scripts/ingest_validate.py frontmatter-check sources/<slug>.md`. The frontmatter
  is only fully populated now (date fields from 5b, scope from 5c), so this is the right moment.
  Exit 1 means a required field is absent or empty (JSON `missing[]`), a date rung is inconsistent
  (`problems[]`), or the `capture_reconciliation` tally is malformed (`tally_problems[]`) -> HARD
  STOP, fix it, do NOT commit the db rows against an incomplete parity copy. Exit 2 is a
  missing/unparseable file -> fix and re-run. Only exit 0 proceeds. (The optional `--original
  <pdf>` flag additionally spot-checks the tally's `pages:` count, but it is redundant with A.1 —
  do not treat it as a required step.)
  - **RE-RUN ORDER (learned the hard way, 2026-07-29):** every gate verdict is void the moment
    the parity file changes. If you edit the parity copy after running reconcile / A.6 /
    frontmatter-check — including a one-line frontmatter fix — RE-RUN all three before the write.
    Edit, then gate; never gate, then edit.
- **`single_draw` (no parity file):** there is no file to read frontmatter from, but the SAME
  required fields must still hold — on the ROW + snippet, not in a file. Run
  `$VENVPY .../scripts/ingest_validate.py frontmatter-check --capture-mode single_draw --row-json <json>`
  where `<json>` carries the prospective `sources` field values (population, geography,
  date_published, freshness_contract) plus the `passages.snippet`. It asserts scope
  (population/geography) is present, `date_published` is set, `freshness_contract ∈
  {frozen, point_in_time}`, AND that a scope TOKEN appears in the snippet. Exit 1 = a
  required field missing or NO scope token in the snippet -> HARD STOP, same as a parity
  source. A lightweight row missing scope or `date_published` fails closed exactly as a heavy
  one would; "lightweight" relaxes the parity FILE, never the scope/spine requirement.
  **This gate is a presence floor, not a weld proof** — it emits `weld: "unverified"` and the
  84% case (number severable, scope token in an unrelated clause) would pass it. The weld is
  enforced by the human weld-test at capture (step 4 above / `posture-rules.md`), never by this
  exit code. Treat exit 0 as "fields present, now confirm the weld held," not "the weld passed."

Before the three-table write, validate `freshness_contract` fail-closed: it MUST be `frozen`
or `point_in_time` (never NULL, never `excluded`). When it is `point_in_time`, the parity copy
MUST carry `date_snapshot:` in frontmatter AND the SNAPSHOT WARNING block in its provenance
section (see `shared/parity-template.md`); a `frozen` source omits both. The re-ingest
teardown UPDATE never names `freshness_contract` (preserve by omission).

## R-LEGAL: optional refusal of primary legal/regulatory sources (OFF by default)

By default statutes, regulations and court opinions ingest like any other source. Users who
keep primary law in a separate system can set `"exclude_primary_legal": true` in
`$LORE_HOME/config.json`. Everything below applies ONLY when that is set.

When enabled, a URL classified as primary legal/regulatory text (statute, regulation, court
opinion, official decision) is OUT OF BOUNDS for the corpus. capture.py runs this gate FIRST,
before any render, and again on the post-redirect final URL. On a match it exits 3 and appends
the refusal to the exclusion ledger (`excluded.log.jsonl`, append-only). When capture.py exits
3: write NO db row and NO parity copy. Surface the refusal and tell the user that
primary legal text has to be researched and verified outside lore.

Detection has THREE tiers (capture.py `detect_legal`), tuned so non-legal government content
(stats, agency reports, news) ingests normally:
- **Pure-legal host** (congress.gov, govinfo.gov, federalregister.gov, ecfr.gov,
  regulations.gov, supremecourt.gov, uscourts.gov, legislation.gov.uk, eur-lex/curia.europa.eu)
  → refuse on the HOST alone. These hosts serve only primary text.
- **Agency / generic gov host** (ftc.gov, sec.gov, cfpb.gov, justice.gov, edpb.europa.eu, and
  any `*.gov` / `*.gov.xx` / `*.gouv.xx` / gov.uk) → refuse ONLY when the URL ALSO carries a
  legal path/number signal (`/rules`, `/cfr/`, `/legal-library`, `/final/`, statute/CELEX/USC
  numbers...). A bare agency host is NOT refused: census.gov stats, nist.gov benchmarks,
  nasa.gov news, gov.uk service pages all ingest.
- **Non-gov host** → refuse only on a STRONG statute signal (statute/USC/CELEX/CFR/docket
  number or path). A vendor's `/rules/` page is not a statute.

Boundary: this wall is around PRIMARY legal text only. A law-firm blog or journalism
*summarizing* a ruling is commentary, not the statute — a normal source whose contract is
judged like any other (usually `point_in_time`). Policy overrides mechanics: a dated legal PDF
whose mechanics look `frozen` is still refused.

The ledger is idempotent: a previously refused URL (matched by canonical URL) short-circuits
to exit 3 on the next attempt without re-rendering. A corrupt ledger fails LOUD.

## R10: capture failure PAUSES, loudly and per-source

On any capture failure (including mid-folder), once the step 1 cascade is exhausted, STOP that source and present: the named
reason (`failure.category`), what was tried (`failure.what_was_tried`), and an actionable
choice: fix the link / supply a local artifact / skip-as-dead / defer. `prompt_human` =
true means the case is inherently ambiguous (soft paywall, OCR margin, short stub):
always ask the user, never auto-decide. A deferred or skipped source writes NO `sources` row (a NOT AVAILABLE TO LORE stub is not one) and is
recorded in the session ingest-log `.md`. Never write a parity copy for a failed capture.

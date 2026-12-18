# Dev decisions

Decision record and open backlog for this plugin. Each entry: the decision, the
alternatives rejected, and the date. Open items live under `## Open`; shipped items
move to `learnings.md` with the date.

## Open

From the 2026-12-17 test batch (2 small PDFs: a 2-page text PDF and a 1-page image-only scan).
Each worker used about 75k tokens, mostly loading instructions, for sources under 100 words.

- **A.6 clean-review passes silently on image-only pages (fidelity gap).** On an OCR'd page,
  the independent `get_text` baseline is ~0 words (here: 1 word against 43 OCR words). The
  85% floor clears trivially, and the gate returns exit 0 with `clean_review_pass: true`
  while checking nothing. Proposed fix: return `degenerate_baseline: true` and a non-pass
  status when the independent count is far below the sidecar and the pages are in
  `ocr_pages[]`. Until then, the controller should treat A.6 on scans as not-run and rely on
  the visual two-pass read plus the mandatory OCR `low_confidence` flag.
- **reconcile `paste_landed_pct` is a ratio, not a percent.** It returned `8.6047` for
  370/43 words. Either multiply by 100 or rename the field. Cosmetic, but it misleads
  anyone reading the payload.
- **paste-pdf flattens space-aligned plain-text tables into one line.** On Riverside p2 the
  worker had to add a markdown table under the paste by hand. Proposed fix: detect
  column-aligned runs and emit them as markdown. Two-pass matching still applies to the
  hand-built table until this ships.
- **Cost idea (fidelity-neutral): inline single-file path for tiny batches.** A batch of
  very small sources (under ~2 pages, no charts) could run inline in the controller,
  since chart-patch context bleed is the only reason Pillar C isolates workers and these
  sources have no charts. Needs a size threshold defined before adoption.

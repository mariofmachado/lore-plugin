"""Tests for the two non-blocking paste-pdf signals (Group 5):

5A reflow_suspect — a print-to-PDF of a scrolling web page is ONE logical page with a huge
   words-per-page count. It tempts a "clean up the reflow" paste that then fails reconcile A.4.
   The signal tells the worker to paste the RAW verbatim floor first, never a de-reflowed copy.

5B preview_pdf — a publisher "section snippets" PDF (ScienceDirect/Elsevier) extracts cleanly
   but every body section truncates mid-sentence at an access wall ("Purchase PDF", "section
   snippets"); the RESULTS are absent. It looks like full text and is a paywall in a PDF costume.
   The signal warns when access-wall markers are present AND the body is short.

Both are computed by PURE helpers (no pymupdf needed), tested directly here. The helpers feed
non-blocking payload fields in cmd_paste_pdf, exactly like capture.py's thin_render_signal.

Standalone-runnable (no pytest): `python3 test_paste_pdf_signals.py`.
"""
import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "ingest_validate.py"


def _load():
    spec = importlib.util.spec_from_file_location("ingest_validate", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


v = _load()


# --- 5A reflow_suspect ---
def test_reflow_suspect_single_huge_page():
    # 1 page, ~65,500 words (the src 89 print-to-PDF-of-a-scroll case) -> suspect.
    assert v._reflow_suspect(page_count=1, words_per_page=[65500]) is True


def test_reflow_suspect_normal_multipage_pdf():
    # A real 41-page report with normal density -> NOT suspect.
    assert v._reflow_suspect(page_count=41, words_per_page=[300] * 41) is False


def test_reflow_suspect_short_single_page_not_suspect():
    # A genuine 1-page document with normal word count is NOT a reflow.
    assert v._reflow_suspect(page_count=1, words_per_page=[400]) is False


def test_reflow_suspect_two_huge_pages():
    # Up to 2 pages with a huge page still flags (a 2-page print of a long scroll).
    assert v._reflow_suspect(page_count=2, words_per_page=[5000, 40000]) is True


# --- 5B preview_pdf ---
def test_preview_pdf_access_wall_markers_short_body():
    body = ("Abstract. We study X. Introduction. The field has Y... "
            "To read the full article, Purchase PDF or use Organizational access. "
            "section snippets")
    assert v._preview_pdf_signal(body, total_words=400) is True


def test_preview_pdf_no_markers_is_clean():
    body = "A normal full-text paper with Results: beta = 0.34, t = 2.1, p < .01 and a full Discussion."
    assert v._preview_pdf_signal(body, total_words=400) is False


def test_preview_pdf_markers_but_long_body_not_flagged():
    # A long document that merely MENTIONS "purchase PDF" in passing (e.g. a guide ABOUT paywalls)
    # is not a preview — the signal needs markers AND a short body.
    body = "Purchase PDF is a phrase. " + ("real content word " * 6000)
    assert v._preview_pdf_signal(body, total_words=6000) is False


def test_preview_pdf_case_insensitive_markers():
    body = "We find... PURCHASE PDF ... GET FULL-TEXT ACCESS"
    assert v._preview_pdf_signal(body, total_words=300) is True


# --- payload wiring is exercised via the real cmd_paste_pdf only when pymupdf is present;
#     here we assert the helpers exist and are wired (the constants are defined) ---
def test_signal_constants_defined():
    assert isinstance(v.REFLOW_SUSPECT_WORDS_PER_PAGE, int)
    assert isinstance(v.PREVIEW_PDF_MAX_WORDS, int)
    assert isinstance(v.PREVIEW_PDF_MARKERS, (tuple, list)) and v.PREVIEW_PDF_MARKERS


if __name__ == "__main__":
    failures = []
    for name, obj in sorted(globals().items()):
        if callable(obj) and name.startswith("test_"):
            try:
                obj()
                print(f"  ok  {name}")
            except Exception as e:  # noqa: BLE001
                failures.append((name, e))
                print(f"FAIL  {name}: {e}")
    if failures:
        print(f"\n{len(failures)} FAILED")
        sys.exit(1)
    print(f"\nall {sum(1 for n in globals() if n.startswith('test_'))} passed")

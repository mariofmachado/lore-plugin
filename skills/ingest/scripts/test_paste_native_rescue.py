"""Tests for paste-pdf PASS 3 (native-text rescue).

THE BUG THIS GUARDS (observed 2026-07-29 on a 28-page interim report):
`pymupdf4llm.to_markdown()` can classify a page's TEXT spans as image content and emit
"**==> picture [W x H] intentionally omitted <==**" instead of the words, even though the page
has a perfectly good NATIVE text layer. On that document 25 of 28 pages under-extracted:
1,947 markdown words against 8,380 raw-text words (~77% of the document silently missing).

BOTH pre-existing guards were blind to it:
  - the PASS 2 OCR trigger keys on `words_per_page == 0`, and page furniture (headers, page
    numbers, stray labels) left 8-20 words on every page, so it never matched;
  - the whole-doc `PASTE_EMPTY_TOTAL_WORDS = 10` floor was cleared ~195x over.
So paste-pdf exited 0, reported `ocr_pages: []` and `empty_pages: []`, and handed back a body
that looked complete and was mostly picture placeholders. That is the exact "partial copy that
looks complete" failure Gate A exists to stop, arriving with every mechanical signal green.

OCR IS NOT THE FIX: forced OCR on the affected pages returned FEWER words than native
(14/2/3 vs 766/354/243) and recovered none of the target content. The text layer was always
there; only to_markdown's span classification failed. Hence a rescue that swaps in pymupdf's
own get_text("text"), not another OCR pass.

Standalone-runnable (no pytest): `python3 test_paste_native_rescue.py`.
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


# --- the real-world regression: actual per-page numbers ---
def test_mtg_underextracted_pages_are_rescued():
    # Real (md_words, raw_words) pairs from that report. All must rescue.
    for md, raw in [(18, 240), (20, 422), (36, 427), (9, 113), (12, 273),
                    (17, 296), (26, 288), (16, 131), (8, 333), (13, 117)]:
        assert v._needs_native_rescue(md, raw) is True, f"{md}/{raw} should rescue"


def test_mtg_borderline_page_rescues():
    # p16 was the least-bad page at 114/200 = 0.57, still under the 0.60 ratio.
    assert v._needs_native_rescue(114, 200) is True


# --- healthy pages must NEVER be touched (the regression risk) ---
def test_healthy_page_not_rescued():
    # to_markdown normally returns MORE tokens than raw text (it adds table pipes/markup),
    # so a healthy page's ratio is >= 1.0.
    assert v._needs_native_rescue(300, 300) is False
    assert v._needs_native_rescue(420, 300) is False


def test_slightly_lossy_page_not_rescued():
    # Markdown dropping a little whitespace-ish content is normal, not a rescue case.
    assert v._needs_native_rescue(280, 300) is False   # 0.93
    assert v._needs_native_rescue(200, 300) is False   # 0.67, above the 0.60 floor


# --- sparse pages are left alone (title cards, section dividers) ---
def test_sparse_page_below_min_raw_words_not_rescued():
    # A genuine title page with 12 raw words: too little to judge, never rescue.
    assert v._needs_native_rescue(0, 12) is False
    assert v._needs_native_rescue(2, 19) is False      # just under the 20-word floor


def test_at_min_raw_words_boundary_is_judged():
    # Exactly at the floor, the page IS judged (>= 20 raw words).
    assert v._needs_native_rescue(0, 20) is True
    assert v._needs_native_rescue(19, 20) is False     # 0.95, healthy


# --- an image-only page (the PASS 2 OCR case) has no raw text, so PASS 3 declines it ---
def test_true_image_only_page_left_to_ocr():
    # A scanned page has no native text layer at all: raw_words == 0. PASS 3 must NOT claim it
    # (there is nothing to swap in); PASS 2's OCR owns that case.
    assert v._needs_native_rescue(0, 0) is False


def test_rescue_constants_defined():
    assert isinstance(v.PASTE_RESCUE_RATIO, float) and 0 < v.PASTE_RESCUE_RATIO < 1
    assert isinstance(v.PASTE_RESCUE_MIN_RAW_WORDS, int) and v.PASTE_RESCUE_MIN_RAW_WORDS > 0


# --- the NEAR-MISS band: the 0.60 cut came from ONE document, so the band above it where the
#     choice is load-bearing must be REPORTED, not silently decided. A corpus-wide measurement
#     (2026-07-29, 737 judged pages) found 3.5% of pages in 0.50-0.75, including 14 pages of one report
#     that are genuinely lossy but sit above the cut. ---
def test_near_miss_band_is_above_rescue_cut():
    assert v.PASTE_RESCUE_NEAR_MISS > v.PASTE_RESCUE_RATIO


def test_near_miss_band_is_not_rescued():
    # A page at 0.71 (seen on two real pages) must NOT rescue — it only gets reported.
    assert v._needs_native_rescue(71, 100) is False
    # ...and one at 0.59 (also real) must rescue.
    assert v._needs_native_rescue(59, 100) is True


# --- placeholder inflation: to_markdown's OWN "picture omitted" text is 6 words per
#     placeholder, so a page that is ENTIRELY placeholders can post a healthy ratio and escape
#     rescue. One page: 31 placeholders = 243 "words" vs 340 real raw words = 0.71, over the cut,
#     while the page held ZERO extracted text (340 words of APM definitions were lost). ---
def test_md_content_words_excludes_picture_placeholders():
    ph = "**==> picture [462 x 15] intentionally omitted <==**"
    assert v._md_content_words(ph) == 0
    assert v._md_content_words(ph * 31) == 0
    assert v._md_content_words(f"real text here {ph} and more") == 5


def test_placeholder_only_page_is_rescued_after_fix():
    # The placeholder-only shape: a page whose md "words" are all placeholder noise must rescue.
    ph = "**==> picture [462 x 15] intentionally omitted <==**"
    page = ph * 31
    assert v._md_content_words(page) == 0
    assert v._needs_native_rescue(v._md_content_words(page), 340) is True


def test_md_content_words_keeps_real_prose_intact():
    assert v._md_content_words("the quick brown fox") == 4


def test_near_miss_upper_edge_is_clean():
    # At/above the near-miss ceiling a page is neither rescued nor flagged.
    assert v._needs_native_rescue(85, 100) is False
    assert 85 >= v.PASTE_RESCUE_NEAR_MISS * 100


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

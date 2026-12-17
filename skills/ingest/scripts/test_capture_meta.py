"""Tests for capture.py metadata extraction (4B): JSON-LD datePublished/dateModified +
og:title / JSON-LD headline. These are reliably present in page HTML and load-bearing for
Gate B (verbatim title) and pubdate resolution, but neither comes through the rendered text
floor — so every web worker hand-greps the raw HTML for them. capture.py now emits them.

Standalone-runnable (no pytest in the plugin venv): `python3 test_capture_meta.py`.
"""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "capture.py"


def _load():
    spec = importlib.util.spec_from_file_location("capture", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cap = _load()


# --- JSON-LD article block: the common case (NewsArticle / Article schema) ---
HTML_JSONLD = """\
<html><head>
<title>Some Nav Chrome | SiteName</title>
<meta property="og:title" content="The Real Headline of the Piece" />
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"NewsArticle",
 "headline":"The Real Headline of the Piece",
 "datePublished":"2024-03-15T08:00:00Z",
 "dateModified":"2024-04-01T12:30:00Z"}
</script>
</head><body><p>Body text.</p></body></html>
"""


def test_jsonld_date_published_extracted():
    meta = cap.extract_meta(HTML_JSONLD)
    assert meta["date_published_candidate"] == "2024-03-15T08:00:00Z", meta


def test_jsonld_date_modified_extracted():
    meta = cap.extract_meta(HTML_JSONLD)
    assert meta["date_modified"] == "2024-04-01T12:30:00Z", meta


def test_og_title_extracted():
    meta = cap.extract_meta(HTML_JSONLD)
    assert meta["og_title"] == "The Real Headline of the Piece", meta


def test_jsonld_headline_extracted():
    meta = cap.extract_meta(HTML_JSONLD)
    assert meta["jsonld_headline"] == "The Real Headline of the Piece", meta


# --- og:article:published_time fallback when JSON-LD has no date ---
HTML_OG_TIME = """\
<html><head>
<meta property="og:title" content="OG Only Title" />
<meta property="article:published_time" content="2023-11-20" />
<meta property="article:modified_time" content="2023-11-21" />
</head><body><p>Body.</p></body></html>
"""


def test_og_published_time_fallback():
    meta = cap.extract_meta(HTML_OG_TIME)
    assert meta["date_published_candidate"] == "2023-11-20", meta
    assert meta["date_modified"] == "2023-11-21", meta
    assert meta["og_title"] == "OG Only Title", meta


# --- absent metadata: keys present but empty/None, never a crash ---
HTML_BARE = "<html><head><title>Just A Title</title></head><body>x</body></html>"


def test_absent_meta_returns_empty_not_crash():
    meta = cap.extract_meta(HTML_BARE)
    # Keys always present (stable contract), values falsy when absent.
    for k in ("date_published_candidate", "date_modified", "og_title", "jsonld_headline"):
        assert k in meta, f"{k} missing from contract: {meta}"
    assert not meta["date_published_candidate"]
    assert not meta["og_title"]


def test_malformed_jsonld_does_not_crash():
    # A broken JSON-LD block must not raise; date just comes back empty (or from og fallback).
    html = ('<html><head><script type="application/ld+json">{not valid json,,,</script>'
            '<meta property="og:title" content="Fallback Title"/></head><body>x</body></html>')
    meta = cap.extract_meta(html)
    assert meta["og_title"] == "Fallback Title", meta
    assert not meta["jsonld_headline"]


# --- the payload wiring: classify() includes the meta keys on a successful capture ---
def test_classify_payload_includes_meta():
    # classify() counts extract_main_text(html), so the HTML body must carry enough real prose
    # to clear the failure floors. Embed the JSON-LD/og metadata in a content-rich page.
    paras = "".join(f"<p>This is body paragraph number {i} with several real words in it.</p>"
                    for i in range(120))
    html = HTML_JSONLD.replace("<p>Body text.</p>", paras)
    payload, code = cap.classify("https://example.com/article", 200,
                                 "https://example.com/article", html, "ignored body_text")
    assert code == 0, payload
    assert payload["date_published_candidate"] == "2024-03-15T08:00:00Z", payload
    assert payload["og_title"] == "The Real Headline of the Piece", payload


# --- a small extract from a page that rendered far more text (cookie banner, menu) ---
def _thin(visible_words):
    html = "<html><body><article><p>" + "We need your consent to use cookies. " * 10 + "</p></article></body></html>"
    return cap.classify("https://example.com/x", 200, "https://example.com/x", html,
                        "word " * visible_words)


def test_small_extract_from_large_page_is_flagged():
    payload, code = _thin(1000)
    assert code == 0 and payload.get("thin_render_signal") is True, payload
    assert payload["used_visible_text"] is True and payload["word_count"] == 1000, payload


def test_short_page_is_not_flagged():
    payload, code = _thin(90)
    assert code == 0 and "thin_render_signal" not in payload, payload


def test_403_is_blocked_not_a_paywall():
    for status, want in ((401, "blocked"), (403, "blocked"), (429, "blocked"), (402, "hard_paywall")):
        payload, code = cap.classify("https://e.org/a", status, "https://e.org/a", "<html></html>", "")
        assert code == 1 and payload["failure"]["category"] == want, payload


def test_fallback_reader_is_asked_for_until_chosen():
    old = os.environ.get("LORE_HOME")
    with tempfile.TemporaryDirectory() as home:
        os.environ["LORE_HOME"] = home
        try:
            advice = cap.fallback_advice()
            assert advice["web_fallback"] is None and "ask the user" in advice["next_step"], advice
            (Path(home) / "config.json").write_text('{"web_fallback": ["chrome", "manual"]}')
            advice = cap.fallback_advice()
            assert advice["web_fallback"] == ["chrome", "manual"], advice
            assert "firecrawl" not in advice["next_step"].lower(), advice
        finally:
            os.environ.pop("LORE_HOME") if old is None else os.environ.update(LORE_HOME=old)


# --- standalone runner (no pytest) ---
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

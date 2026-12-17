"""Tests for the web-source coverage gate (4A): reconcile's A.1/A.4 were PDF-only, so web
sources had NO mechanical completeness check — flagged independently by 9 of 12 ingest workers,
and the corpus is now majority-web. capture.py emits `word_count` for the rendered text; the
worker passes it as the web A.4 baseline (--web-baseline-words). The parity body must be >= 90%
of that baseline, or the paste was truncated. A web original with NO baseline fails closed.

Standalone-runnable (no pytest): `python3 test_reconcile_web.py`.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "ingest_validate.py"

FRONTMATTER = """\
---
source_name: "A Web Article"
source_url: "https://example.com/article"
source_format: web
status: ingested
---

"""


def _parity(tmp, body, name="parity.md"):
    p = Path(tmp) / name
    p.write_text(FRONTMATTER + body, encoding="utf-8")
    return p


def _run(original, parity, *extra):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "reconcile", original, str(parity), *extra],
        capture_output=True, text=True,
    )
    return proc.returncode, proc.stdout


# A non-PDF "original" path (web sources have no local PDF; the original arg is the URL or a
# placeholder). The gate keys off the .pdf suffix, so any non-.pdf original takes the web path.
WEB_ORIGINAL = "https://example.com/article"


def test_web_full_paste_passes():
    with tempfile.TemporaryDirectory() as tmp:
        body = "word " * 1000  # 1000 body words
        parity = _parity(tmp, body)
        code, out = _run(WEB_ORIGINAL, parity, "--web-baseline-words", "1000")
        assert code == 0, out
        payload = json.loads(out)
        assert payload["coverage"]["applicable"] is True, payload
        assert payload["pass"] is True, payload


def test_web_truncated_paste_fails():
    with tempfile.TemporaryDirectory() as tmp:
        body = "word " * 500  # only 500 of a 1000-word baseline = 50%
        parity = _parity(tmp, body)
        code, out = _run(WEB_ORIGINAL, parity, "--web-baseline-words", "1000")
        assert code == 1, out
        payload = json.loads(out)
        assert payload["pass"] is False, payload
        assert any("A.4" in r for r in payload["mismatch_reasons"]), payload


def test_web_just_above_floor_passes():
    with tempfile.TemporaryDirectory() as tmp:
        body = "word " * 905  # 90.5% of 1000, just above the 90% floor
        parity = _parity(tmp, body)
        code, out = _run(WEB_ORIGINAL, parity, "--web-baseline-words", "1000")
        assert code == 0, out


def test_web_original_without_baseline_fails_closed():
    # The whole point of 4A: a web source with no coverage check is the blind spot. If the
    # baseline is not supplied, the gate must FAIL CLOSED, not silently pass as "not applicable".
    with tempfile.TemporaryDirectory() as tmp:
        parity = _parity(tmp, "word " * 1000)
        code, out = _run(WEB_ORIGINAL, parity)  # no --web-baseline-words
        assert code == 1, out
        payload = json.loads(out)
        assert payload["pass"] is False, payload
        assert any("baseline" in r.lower() for r in payload["mismatch_reasons"]), payload


def test_web_zero_baseline_fails_closed():
    with tempfile.TemporaryDirectory() as tmp:
        parity = _parity(tmp, "word " * 1000)
        code, out = _run(WEB_ORIGINAL, parity, "--web-baseline-words", "0")
        assert code == 1, out
        assert json.loads(out)["pass"] is False


def test_pdf_path_takes_pdf_branch_not_web():
    # A .pdf original must take the PDF path even if --web-baseline-words is present (the web arg
    # is ignored for PDFs). A missing .pdf original now fails closed with exit 2 + a JSON error
    # (the parity-guard contract), NEVER an unhandled traceback and never the web branch.
    with tempfile.TemporaryDirectory() as tmp:
        parity = _parity(tmp, "word " * 1000)
        code, out = _run(str(Path(tmp) / "original.pdf"), parity, "--web-baseline-words", "1000")
        assert code == 2, out
        payload = json.loads(out)  # must be JSON, not a traceback
        assert "PDF original not found" in payload.get("error", ""), payload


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

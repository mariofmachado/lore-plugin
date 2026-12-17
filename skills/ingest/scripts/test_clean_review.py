"""Tests for A.6 CLEAN REVIEW (independent-baseline coverage audit).

WHY A.6 EXISTS (the hole A.4 structurally cannot cover):
A.4 compares the parity body against `<slug>.paste.json`'s `total_words` — a baseline written BY
paste-pdf. When the paste itself under-extracts, the sidecar records the LOSS as the target, and
A.4 passes a self-consistent lie. Observed 2026-07-29: a 28-page interim report's paste captured 1,947 of
8,380 words (~77% missing) and A.4 could not have detected it, because the broken number WAS the
baseline. A cached/derived baseline can never audit the extraction that produced it.

A.6 re-derives the count from the ORIGINAL through a DIFFERENT code path (pymupdf `get_text`,
not pymupdf4llm `to_markdown`) so the baseline cannot inherit the paste's blind spot. That is what
"clean review" means here: a fresh read of the source, never the cached version.

DIRECTIONALITY (deliberate): A.6 is a FLOOR, not a band. A parity copy legitimately exceeds the
raw text count because the model ADDS chart-patch tables and the structured-comparable-fields
section on top of the paste. Real corpus ratios run to 1611% on chart-dense sources. Only the
SHORTFALL direction is a defect.

Standalone-runnable (no pytest): `python3 test_clean_review.py`.
"""
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "ingest_validate.py"


def _load():
    spec = importlib.util.spec_from_file_location("ingest_validate", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


v = _load()


# --- _parity_body_words: frontmatter and (pNN) anchors must not count as content ---
def test_body_words_strips_frontmatter():
    text = ('---\nsource_name: "A Very Long Title With Many Words Here Indeed"\n'
            'source_tier: 1\n---\nbody one two three\n')
    assert v._parity_body_words(text) == 4          # "body one two three"


def test_body_words_strips_page_anchors():
    text = "---\nx: 1\n---\n(p1)\nalpha beta\n\n(p2)\ngamma delta\n"
    assert v._parity_body_words(text) == 4          # anchors excluded


def test_body_words_handles_no_frontmatter():
    assert v._parity_body_words("just four plain words") == 4


def test_body_words_handles_page_range_anchor():
    assert v._parity_body_words("(p1-41) alpha beta gamma") == 3


# --- threshold constant sanity ---
def test_threshold_constant_is_a_floor_under_one():
    assert isinstance(v.CLEAN_REVIEW_MIN_PCT, float)
    assert 0 < v.CLEAN_REVIEW_MIN_PCT < 1


# --- _content_words: the two inflators that made A.6 fire on a COMPLETE parity copy.
#     Found 2026-07-29 auditing a 41-page report: it read 62.8% and was actually 112.7% once
#     letter-spaced display type and per-page boilerplate were excluded. A false positive here
#     is worse than a miss: it pressures the operator to PAD a parity file to satisfy a number. ---
def test_content_words_drops_letter_spacing_artifacts():
    # "I M P R O V I N G" is one word set as display type; get_text returns 9 single-char tokens.
    assert v._content_words("I M P R O V I N G") == 0
    assert v._content_words("real words I M P R O V I N G here") == 3


def test_content_words_keeps_normal_prose():
    assert v._content_words("the quick brown fox jumped") == 5


def test_content_words_keeps_two_char_tokens():
    # Two-char tokens are real words ("in", "of", "$5"); only single chars are the artifact.
    assert v._content_words("in of at by") == 4


def test_content_words_empty_and_whitespace():
    assert v._content_words("") == 0
    assert v._content_words("   \n\t  ") == 0


# --- end-to-end via the CLI, on synthesized PDFs (no corpus dependency: a test that
#     depends on one corpus file is a test that lies, per learnings.md 2026-06-15) ---
def _make_pdf(path, pages_text):
    import pymupdf
    doc = pymupdf.open()
    for body in pages_text:
        pg = doc.new_page()
        pg.insert_text((72, 72), body, fontsize=11)
    doc.save(str(path))
    doc.close()


def _run(original, parity):
    p = subprocess.run([sys.executable, str(SCRIPT), "clean-review", str(original), str(parity)],
                       capture_output=True, text=True)
    return p.returncode, json.loads(p.stdout)


def test_cli_fails_on_short_parity():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        pdf = td / "s.pdf"
        # 3 pages x 20 words = 60 words in the original
        _make_pdf(pdf, [" ".join(f"word{i}{j}" for j in range(20)) for i in range(3)])
        parity = td / "s.md"
        parity.write_text("---\nx: 1\n---\n(p1)\n" + " ".join(f"only{j}" for j in range(10)))
        rc, out = _run(pdf, parity)
        assert rc == 1, out
        assert out["clean_review_pass"] is False
        assert out["parity_body_words"] == 10
        assert "unaccounted for" in out["reason"]


def test_cli_passes_on_complete_parity():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        pdf = td / "s.pdf"
        words = [" ".join(f"w{i}x{j}" for j in range(20)) for i in range(3)]
        _make_pdf(pdf, words)
        parity = td / "s.md"
        parity.write_text("---\nx: 1\n---\n(p1)\n" + "\n".join(words))
        rc, out = _run(pdf, parity)
        assert rc == 0, out
        assert out["clean_review_pass"] is True


def test_cli_passes_when_parity_exceeds_raw():
    # chart-patch tables + structured fields legitimately push the body ABOVE the raw count.
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        pdf = td / "s.pdf"
        words = [" ".join(f"w{j}" for j in range(20))]
        _make_pdf(pdf, words)
        parity = td / "s.md"
        parity.write_text("---\nx: 1\n---\n(p1)\n" + words[0] + "\n" +
                          " ".join(f"added{j}" for j in range(200)))
        rc, out = _run(pdf, parity)
        assert rc == 0, out
        assert out["pct_of_independent"] > 1.0


def test_cli_flags_paste_failure_fingerprint_from_sidecar():
    # A sidecar far below the independent read IS the paste-failure signature: name it even
    # when the parity body itself clears the floor.
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        pdf = td / "s.pdf"
        words = [" ".join(f"w{i}x{j}" for j in range(30)) for i in range(3)]
        _make_pdf(pdf, words)
        parity = td / "s.md"
        parity.write_text("---\nx: 1\n---\n(p1)\n" + "\n".join(words))
        (td / "s.paste.json").write_text(json.dumps({"total_words": 5}))   # the broken baseline
        rc, out = _run(pdf, parity)
        assert rc == 0, out                       # body is complete, so the gate passes
        assert "paste_failure_fingerprint" in out  # ...but the broken sidecar is still called out


def test_cli_exit2_on_missing_files_and_non_pdf():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "p.md").write_text("x")
        rc, out = _run(td / "nope.pdf", td / "p.md")
        assert rc == 2 and "error" in out
        (td / "a.txt").write_text("x")
        rc, out = _run(td / "a.txt", td / "p.md")
        assert rc == 2 and "PDF-only" in out["error"]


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

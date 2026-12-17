#!/usr/bin/env python3
"""Integration fixtures for the paste-first lore:ingest refactor.

Run under the plugin venv (needs pymupdf4llm for the paste-pdf scenarios):
    lore-plugin/.venv/bin/python lore-plugin/skills/ingest/scripts/test_paste_first.py

Covers the seven scenarios in the plan (2026-05-29-002 refactor):
  1. Half-capture (pp 21-41 only, claims 41) -> A.1 FAIL (largest_gap=20).
  2. Full capture (all 41 pp anchored) -> A.1 PASS, A.4 PASS.
  3. Truncated paste (body words << baseline) -> A.4 FAIL.
  4. Clean re-ingest paste-first -> A.1 + A.4 PASS.
  5. Image-only PDF -> Pass-1 empty -> Pass-2 OCR -> ocr_pages non-empty.
  6. Truly unreadable PDF -> total_words < floor -> paste-pdf exit 1 (R10).
  7. Mixed PDF (text + one scanned insert) -> only the insert in ocr_pages.

ALL fixtures are synthesized in-process via pymupdf — the gate must ingest ANY document, so the
tests must not depend on one specific corpus file at a particular path. Scenarios 1-4 synthesize
a generic 41-page text PDF (page count is all they use; the A.4 baseline comes from the sidecar).
Scenarios 5-7 synthesize image-only / mixed PDFs (text rasterized to a pixmap with no text layer)
so the Pass-2 OCR fallback genuinely fires. All need pymupdf (present in the venv).

Scenarios p1-p15 cover the pubdate subcommand (T9/T11 publication-date rung 2) and its
permanent antagonist regression fixtures: future date, <1990 date, missing/garbage
/CreationDate, impossible date (D:20230231), truncated date-only, non-pdf path. Each MUST
demote/route correctly so a fallback date can never be laundered as a real recent date.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VALIDATE = HERE / "ingest_validate.py"
PY = sys.executable  # the venv interpreter when invoked correctly


def synth_pdf(path, n_pages, words_per_page=120):
    """Synthesize a generic n-page text PDF in-process (pymupdf). The reconcile scenarios need
    a real PDF only for its PAGE COUNT and a native text layer — never any specific document's
    content. A self-contained fixture keeps the test portable: it must ingest ANYTHING, so it
    must not depend on one operator's corpus file living at a particular path."""
    import pymupdf
    doc = pymupdf.open()
    for i in range(n_pages):
        pg = doc.new_page()
        pg.insert_textbox(pymupdf.Rect(72, 72, 540, 720),
                          (f"Page {i + 1}. " + "filler words " * words_per_page))
    doc.save(str(path))
    doc.close()
    return path

PASS = "\033[32mPASS\033[0m"
FAIL = "\033[31mFAIL\033[0m"
results = []


def run_validate(*argv):
    p = subprocess.run([PY, str(VALIDATE), *argv], capture_output=True, text=True)
    out = json.loads(p.stdout) if p.stdout.strip() else {}
    return p.returncode, out


def check(name, cond, detail=""):
    results.append((name, cond))
    mark = PASS if cond else FAIL
    print(f"  [{mark}] {name}" + (f"  — {detail}" if detail and not cond else ""))


def make_parity(tmp, pages, words_per_page=None):
    """Write a minimal parity .md with (pNN) anchors for the given page numbers.
    Each page gets `words_per_page` filler words so A.4 can be exercised."""
    n = words_per_page if words_per_page is not None else 50
    body = "\n\n".join(f"(p{pg})\n" + " ".join(["word"] * n) for pg in pages)
    md = "---\nsource_name: \"fixture\"\nstatus: \"ingested\"\n---\n\n# Fixture\n\n" + body
    f = tmp / "parity.md"
    f.write_text(md, encoding="utf-8")
    return f


def make_sidecar(tmp, total_words, name="parity.paste.json"):
    f = tmp / name
    f.write_text(json.dumps({"total_words": total_words}), encoding="utf-8")
    return f


# --- Scenarios 1-4: reconcile coverage logic (no real PDF render) --------------

def scenario_reconcile():
    print("Scenarios 1-4: reconcile coverage gate")
    try:
        import pymupdf  # noqa: F401
    except ImportError:
        check("scenarios 1-4 need pymupdf (synthesized 41pp PDF)", False, "pymupdf not importable")
        return
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        # A generic 41-page PDF stands in for any real report — the gate ingests anything, so the
        # fixture must not depend on one specific corpus document. Page count (41) is all these
        # scenarios use; the baseline word count (5490) is supplied via the sidecar, decoupled
        # from the synthesized file's actual words.
        pdf = synth_pdf(tmp / "report-41pp.pdf", 41)
        BASE = 5490  # the sidecar A.4 baseline (a machine-written total_words, not the file's)

        # 1. Half-capture: only pp 21-41 anchored, original is 41pp -> A.1 FAIL.
        parity = make_parity(tmp, list(range(21, 42)), words_per_page=200)
        make_sidecar(tmp, total_words=BASE)  # full baseline; A.1 should trip first
        code, out = run_validate("reconcile", str(pdf), str(parity))
        a1 = any("A.1" in r for r in out.get("mismatch_reasons", []))
        check("1. half-capture -> A.1 FAIL", code == 1 and a1,
              f"exit={code} reasons={out.get('mismatch_reasons')}")
        check("1. largest_gap == 20", out.get("coverage", {}).get("largest_gap") == 20,
              f"largest_gap={out.get('coverage', {}).get('largest_gap')}")

        # 2. Full capture: all 41 pp anchored, body words >= 90% of baseline -> PASS.
        # 41 pages * 130 words = 5330 ~= 97% of 5490.
        parity = make_parity(tmp, list(range(1, 42)), words_per_page=130)
        make_sidecar(tmp, total_words=BASE)
        code, out = run_validate("reconcile", str(pdf), str(parity))
        check("2. full capture -> PASS", code == 0 and out.get("pass"),
              f"exit={code} reasons={out.get('mismatch_reasons')}")

        # 3. Truncated paste: all pages anchored (no gap) but body words << baseline.
        parity = make_parity(tmp, list(range(1, 42)), words_per_page=10)  # ~410 words
        make_sidecar(tmp, total_words=BASE)
        code, out = run_validate("reconcile", str(pdf), str(parity))
        a4 = any("A.4" in r for r in out.get("mismatch_reasons", []))
        a1 = any("A.1" in r for r in out.get("mismatch_reasons", []))
        check("3. truncated paste -> A.4 FAIL (not A.1)", code == 1 and a4 and not a1,
              f"exit={code} reasons={out.get('mismatch_reasons')}")

        # 4. Re-ingested clean: full anchors + landed paste -> PASS.
        parity = make_parity(tmp, list(range(1, 42)), words_per_page=130)
        make_sidecar(tmp, total_words=BASE)
        code, out = run_validate("reconcile", str(pdf), str(parity))
        check("4. clean re-ingest -> PASS", code == 0 and out.get("pass"),
              f"exit={code} reasons={out.get('mismatch_reasons')}")

        # Extra: missing sidecar -> A.4 FAIL (baseline cannot be forged).
        parity = make_parity(tmp, list(range(1, 42)), words_per_page=130)
        (tmp / "parity.paste.json").unlink(missing_ok=True)
        code, out = run_validate("reconcile", str(pdf), str(parity))
        check("4b. missing sidecar -> A.4 FAIL", code == 1 and
              any("no paste sidecar" in r for r in out.get("mismatch_reasons", [])),
              f"exit={code} reasons={out.get('mismatch_reasons')}")

        # --- antagonist regressions: gate must FAIL CLOSED on these bypasses ---

        # 4c. Range-anchor one-liner: a single (p1-41) line claims all pages with no
        # content. A.1 must ignore range anchors -> all 41 pages read as uncaptured.
        f = tmp / "oneliner.md"
        f.write_text("---\ns: x\n---\n\n(p1-41)\nword word word\n", encoding="utf-8")
        make_sidecar(tmp, total_words=BASE, name="oneliner.paste.json")
        code, out = run_validate("reconcile", str(pdf), str(f),
                                 "--sidecar", str(tmp / "oneliner.paste.json"))
        check("4c. (p1-41) one-liner -> A.1 FAIL (range anchors ignored)",
              code == 1 and any("A.1" in r for r in out.get("mismatch_reasons", [])),
              f"exit={code} reasons={out.get('mismatch_reasons')}")

        # 4d. Anchors with no content: (p1)..(p41) each followed by nothing. The
        # anchor-to-content binding must treat empty-bodied anchors as uncaptured.
        f = tmp / "empty.md"
        f.write_text("---\ns: x\n---\n\n" + "\n".join(f"(p{i})" for i in range(1, 42)),
                     encoding="utf-8")
        make_sidecar(tmp, total_words=BASE, name="empty.paste.json")
        code, out = run_validate("reconcile", str(pdf), str(f),
                                 "--sidecar", str(tmp / "empty.paste.json"))
        check("4d. content-free anchors -> A.1 FAIL",
              code == 1 and any("A.1" in r for r in out.get("mismatch_reasons", [])),
              f"exit={code} reasons={out.get('mismatch_reasons')}")

        # 4e. Zero-baseline sidecar must FAIL CLOSED (not skip A.4). Full anchors+content
        # so A.1 passes; only the {"total_words":0} sidecar should trip A.4.
        parity = make_parity(tmp, list(range(1, 42)), words_per_page=130)
        (tmp / "parity.paste.json").write_text('{"total_words": 0}', encoding="utf-8")
        code, out = run_validate("reconcile", str(pdf), str(parity))
        check("4e. zero-baseline sidecar -> A.4 FAIL (fail closed)",
              code == 1 and any("A.4" in r for r in out.get("mismatch_reasons", [])),
              f"exit={code} reasons={out.get('mismatch_reasons')}")

        # 4f. Code-block anchor injection: one real page (p1) outside a fence; pages
        # 2-41 are fabricated (pNN) tokens INSIDE a ``` fence. A.1 must blank the fence
        # first -> only p1 captured -> contiguous gap 2-41.
        f = tmp / "inject.md"
        fenced = "\n".join(f"(p{i}) fabricated anchor inside code block extra words"
                           for i in range(2, 42))
        f.write_text("---\ns: x\n---\n\n(p1)\nreal prose with plenty of words here on "
                     "page one indeed yes\n\n```\n" + fenced + "\n```\n", encoding="utf-8")
        make_sidecar(tmp, total_words=BASE, name="inject.paste.json")
        code, out = run_validate("reconcile", str(pdf), str(f),
                                 "--sidecar", str(tmp / "inject.paste.json"))
        captured = out.get("coverage", {}).get("captured_pages", [])
        check("4f. code-block anchor injection -> A.1 FAIL (fence blanked)",
              code == 1 and captured == [1]
              and any("A.1" in r for r in out.get("mismatch_reasons", [])),
              f"exit={code} captured={captured} reasons={out.get('mismatch_reasons')}")


# --- Scenarios 5-7: paste-pdf OCR behavior (need fixture PDFs) ------------------

def scenario_paste_pdf():
    print("Scenarios 5-7: paste-pdf native-first / OCR fallback")
    # Acceptance: a multi-page TEXT PDF -> native paste only, no OCR, real word count + sidecar.
    # Synthesized so the test is self-contained (no dependency on any specific corpus document):
    # the gate must paste-capture ANY text PDF, so the fixture is a generic one.
    try:
        import pymupdf  # noqa: F401
        with tempfile.TemporaryDirectory() as d:
            text_pdf = synth_pdf(Path(d) / "text-report.pdf", 8, words_per_page=200)
            sidecar = Path(d) / "report.paste.json"
            code, out = run_validate("paste-pdf", str(text_pdf), "--sidecar", str(sidecar))
            check("acceptance: native text paste -> exit 0, no OCR",
                  code == 0 and out.get("ocr_pages") == [] and out.get("total_words", 0) > 1000,
                  f"exit={code} ocr_pages={out.get('ocr_pages')} words={out.get('total_words')}")
            check("acceptance: sidecar written with total_words",
                  sidecar.is_file() and json.loads(sidecar.read_text())["total_words"] > 1000)
    except ImportError:
        check("acceptance: native text paste", False, "pymupdf not importable")

    # 6. Truly unreadable PDF -> exit 1 (R10). A 1-page PDF with no text layer and no
    # OCR-able content. We synthesize a minimal blank PDF via pymupdf.
    try:
        import pymupdf
        with tempfile.TemporaryDirectory() as d:
            blank = Path(d) / "blank.pdf"
            doc = pymupdf.open()
            doc.new_page()  # empty page, no text, no image
            doc.save(str(blank))
            doc.close()
            code, out = run_validate("paste-pdf", str(blank))
            check("6. blank/unreadable PDF -> exit 1 (R10)",
                  code == 1 and out.get("paste") is None,
                  f"exit={code} out={out}")
    except ImportError:
        check("6. blank/unreadable PDF -> R10", False, "pymupdf not importable")

    # 5 & 7: synthesize image-only pages (text rasterized to a pixmap, embedded as an
    # image with NO text layer) so Pass-1 native returns empty and Pass-2 OCR must fire.
    try:
        import pymupdf

        def image_only_page(doc, text):
            """Render `text` onto a temp page, rasterize it to a pixmap, then place that
            pixmap as the sole content of a fresh page — leaving no extractable text.
            Large page + 300 DPI keeps the rasterized text big enough for tesseract; the
            caller passes >= PASTE_EMPTY_TOTAL_WORDS (10) words so OCR clears the floor."""
            w, h = 1224, 800
            scratch = pymupdf.open()
            sp = scratch.new_page(width=w, height=h)
            for i, line in enumerate(text.splitlines()):
                sp.insert_text((144, 120 + i * 80), line, fontsize=36)
            pix = sp.get_pixmap(dpi=300)
            scratch.close()
            pg = doc.new_page(width=w, height=h)
            pg.insert_image(pg.rect, pixmap=pix)

        # Multi-line text well above the 10-word R10 floor so OCR success is unambiguous.
        OCR_TEXT = ("INGEST OCR FIXTURE PAGE\nthe quick brown fox jumps\n"
                    "over the lazy dog twice\nmonetization benchmarks data deck")

        # 5. image-only PDF -> Pass 1 empty -> Pass 2 OCR -> ocr_pages non-empty.
        with tempfile.TemporaryDirectory() as d:
            img_pdf = Path(d) / "image_only.pdf"
            doc = pymupdf.open()
            image_only_page(doc, OCR_TEXT)
            doc.save(str(img_pdf))
            doc.close()
            code, out = run_validate("paste-pdf", str(img_pdf))
            check("5. image-only PDF -> OCR fallback fires (ocr_pages non-empty, exit 0)",
                  code == 0 and out.get("ocr_pages") == [1] and out.get("total_words", 0) > 0,
                  f"exit={code} ocr_pages={out.get('ocr_pages')} words={out.get('total_words')}")

        # 7. Mixed PDF: page 1 native text, page 2 image-only -> only page 2 in ocr_pages.
        with tempfile.TemporaryDirectory() as d:
            mixed_pdf = Path(d) / "mixed.pdf"
            doc = pymupdf.open()
            p1 = doc.new_page()
            # insert_textbox wraps within the rect so the native text layer is real
            # (a single long insert_text line overflows the page and extracts as empty).
            p1.insert_textbox(pymupdf.Rect(72, 72, 540, 720),
                              ("nativeword " * 60).strip(), fontsize=11)
            image_only_page(doc, OCR_TEXT)
            doc.save(str(mixed_pdf))
            doc.close()
            code, out = run_validate("paste-pdf", str(mixed_pdf))
            check("7. mixed PDF -> only the scanned insert in ocr_pages (page 1 native)",
                  code == 0 and out.get("ocr_pages") == [2] and out.get("page_count") == 2,
                  f"exit={code} ocr_pages={out.get('ocr_pages')} pages={out.get('page_count')}")
    except ImportError:
        check("5 & 7. OCR-fallback fixtures", False, "pymupdf not importable")


def _make_pdf_with_creationdate(path, d_date):
    """Write a 1-page PDF whose /CreationDate metadata is d_date (a PDF 'D:...' string,
    or None to leave it unset). Used to exercise pubdate's bounds gate + demotion."""
    import pymupdf
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "fixture")
    meta = dict(doc.metadata or {})
    meta["creationDate"] = d_date if d_date is not None else ""
    meta["modDate"] = ""
    doc.set_metadata(meta)
    doc.save(str(path))
    doc.close()


def scenario_pubdate():
    """T9/T11 publication-date fallback rung 2 + antagonist regression fixtures.
    Each known bypass is a permanent fixture that MUST route correctly."""
    print("\nPublication-date (pubdate) scenarios:")

    # Direct parser-unit checks (import the module functions).
    sys.path.insert(0, str(HERE))
    import ingest_validate as iv
    check("p1. valid D: date parses (Unity form D:20230606...+03'00')",
          iv._parse_pdf_date("D:20230606161717+03'00'").date().isoformat() == "2023-06-06")
    check("p2. truncated date-only D:20230606 parses (optional parts default)",
          iv._parse_pdf_date("D:20230606").date().isoformat() == "2023-06-06")
    check("p3. missing-apostrophe tz +0300 parses",
          iv._parse_pdf_date("D:20230606161717+0300") is not None)
    check("p4. empty string -> None (pymupdf missing-field quirk, not a crash)",
          iv._parse_pdf_date("") is None and iv._parse_pdf_date("   ") is None)
    check("p5. impossible date D:20230231 -> None (datetime ValueError caught)",
          iv._parse_pdf_date("D:20230231") is None)
    check("p6. garbage -> None (no traceback)",
          iv._parse_pdf_date("not-a-date") is None)

    # 004: out-of-range tz must DEMOTE the whole date (return None), never zero-fill into a
    # wrong-but-accepted datetime. hh=99 and mm=99 are both out of range.
    check("p6a. out-of-range tz hour (+9900) -> date demoted to None",
          iv._parse_pdf_date("D:20230606161717+9900") is None)
    check("p6b. out-of-range tz minute (+0099) -> date demoted to None",
          iv._parse_pdf_date("D:20230606161717+0099") is None)
    check("p6c. valid in-range tz still parses (regression guard)",
          iv._parse_pdf_date("D:20230606161717-0500") is not None)

    # 004: partial PDF dates must carry TRUE precision (year|month|day), not a fabricated day.
    # A year-only D:2026 zero-fills to 2026-01-01 for the datetime, but precision must say 'year'
    # so the stated > pdf_metadata precision chain doesn't rank it as day-precise.
    check("p6d. year-only D:2026 -> precision 'year'",
          iv._pdf_date_precision("D:2026") == "year")
    check("p6e. month-only D:202605 -> precision 'month'",
          iv._pdf_date_precision("D:202605") == "month")
    check("p6f. full D:20260515 -> precision 'day'",
          iv._pdf_date_precision("D:20260515") == "day")
    check("p6g. unparseable date -> precision None (no fabricated rank)",
          iv._pdf_date_precision("D:20230231") is None)

    # bounds gate: future and <1990 must fail bounds.
    from datetime import datetime, timedelta, timezone
    future = datetime.now(timezone.utc) + timedelta(days=400)
    ancient = datetime(1985, 1, 1, tzinfo=timezone.utc)
    ok_date = datetime(2023, 6, 6, tzinfo=timezone.utc)
    check("p7. future date FAILS T11 bounds", iv._pubdate_bounds_ok(future) is False)
    check("p8. <1990 date FAILS T11 bounds", iv._pubdate_bounds_ok(ancient) is False)
    check("p9. in-range date PASSES T11 bounds", iv._pubdate_bounds_ok(ok_date) is True)
    # p9b. RUNG-1 ('stated') contract: the SAME _pubdate_bounds_ok gate the model must apply
    # to a forgeable prose-extracted 'stated' date. The bounds fn is rung-agnostic (takes a
    # datetime), so a parsed stated string is gated identically to a PDF date -- proving a
    # future/<1990 'stated' date is rejected for that rung and falls through (SKILL T11).
    stated_future = iv._parse_pdf_date(
        (datetime.now(timezone.utc) + timedelta(days=400)).strftime("D:%Y%m%d120000+00'00'"))
    stated_ok = iv._parse_pdf_date("D:20231016120000+00'00'")  # "Published Oct 16, 2023"
    check("p9b. rung-1 stated date: future REJECTED, in-range ACCEPTED (same T11 gate)",
          iv._pubdate_bounds_ok(stated_future) is False
          and iv._pubdate_bounds_ok(stated_ok) is True)

    # End-to-end subcommand checks against synthesized PDFs.
    try:
        import pymupdf  # noqa: F401
        with tempfile.TemporaryDirectory() as d:
            # valid creationDate -> bounds_ok true, ISO date returned
            good = Path(d) / "good.pdf"
            _make_pdf_with_creationdate(good, "D:20210315120000+00'00'")
            code, out = run_validate("pubdate", str(good))
            check("p10. valid /CreationDate -> exit 0, bounds_ok, ISO date",
                  code == 0 and out.get("bounds_ok") is True
                  and out.get("pdf_creation_date") == "2021-03-15",
                  f"exit={code} out={out}")

            # future creationDate -> bounds_ok false (demote to fallback)
            fut = Path(d) / "future.pdf"
            fy = (datetime.now(timezone.utc) + timedelta(days=400)).strftime("%Y%m%d")
            _make_pdf_with_creationdate(fut, f"D:{fy}120000+00'00'")
            code, out = run_validate("pubdate", str(fut))
            check("p11. future /CreationDate -> bounds_ok false (T11 demote)",
                  code == 0 and out.get("bounds_ok") is False, f"out={out}")

            # ancient creationDate -> bounds_ok false
            anc = Path(d) / "ancient.pdf"
            _make_pdf_with_creationdate(anc, "D:19850101120000+00'00'")
            code, out = run_validate("pubdate", str(anc))
            check("p12. <1990 /CreationDate -> bounds_ok false (T11 demote)",
                  code == 0 and out.get("bounds_ok") is False, f"out={out}")

            # missing creationDate -> null, bounds_ok false, clean exit (no traceback)
            empty = Path(d) / "nodate.pdf"
            _make_pdf_with_creationdate(empty, None)
            code, out = run_validate("pubdate", str(empty))
            check("p13. missing /CreationDate -> null + bounds_ok false, clean exit 0",
                  code == 0 and out.get("pdf_creation_date") is None
                  and out.get("bounds_ok") is False, f"exit={code} out={out}")
    except ImportError:
        check("p10-p13. synthesized-PDF pubdate fixtures", False, "pymupdf not importable")

    # non-pdf path -> exit 2 (usage), still JSON not traceback
    with tempfile.TemporaryDirectory() as d:
        txt = Path(d) / "x.txt"
        txt.write_text("hi")
        code, out = run_validate("pubdate", str(txt))
        check("p14. non-pdf path -> exit 2 with JSON error, never a traceback",
              code == 2 and "error" in out, f"exit={code} out={out}")

    # End-to-end: a real PDF with a timezone-suffixed /CreationDate (the common publisher form)
    # -> the ISO date is extracted. Synthesized so the test ingests ANY such PDF, not one file.
    try:
        import pymupdf  # noqa: F401
        with tempfile.TemporaryDirectory() as d:
            dated = Path(d) / "dated.pdf"
            _make_pdf_with_creationdate(dated, "D:20230606120000+03'00'")
            code, out = run_validate("pubdate", str(dated))
            check("p15. PDF with tz /CreationDate -> ISO date extracted",
                  code == 0 and out.get("pdf_creation_date") == "2023-06-06",
                  f"out={out}")
    except ImportError:
        check("p15. PDF with tz /CreationDate", False, "pymupdf not importable")


def main():
    scenario_reconcile()
    scenario_paste_pdf()
    scenario_pubdate()
    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed.")
    if failed:
        print("FAILED: " + ", ".join(failed))
        sys.exit(1)
    print("All integration checks passed.")


if __name__ == "__main__":
    main()

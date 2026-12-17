import json
import re
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "ingest_validate.py"
TEMPLATE = Path(__file__).resolve().parents[3] / "shared" / "parity-template.md"

# A complete, valid PDF-source frontmatter (every required field + original_path present).
COMPLETE_PDF = """\
---
source_name: "Example Health 2023 Clinic Access Report"
source_url: "https://reports.example.com/clinic-access"
source_tier: 2
source_type: platform-disclosure
domain: public-health
confidence: medium
population: "Example Health member clinics"
geography: "global"
comparison_basis: "member clinics only"
date_of_data: "2022"
date_published: "2023"
date_published_precision: stated
source_format: pdf
freshness_contract: frozen
original_path: originals/clinic-access-2023.pdf
capture_reconciliation: "pages: 41, sections: 4"
status: ingested
ingested_at: "2026-05-29 15:40:01"
authors: "Example Health research team"
---

# Body
(p1) some words here for the body.
"""


def _run(path):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "frontmatter-check", str(path)],
        capture_output=True, text=True,
    )
    return proc.returncode, proc.stdout


def _write(tmp_path, text, name="parity.md"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_complete_frontmatter_passes(tmp_path):
    code, out = _run(_write(tmp_path, COMPLETE_PDF))
    assert code == 0, out
    assert json.loads(out)["ok"] is True


def test_each_required_field_missing_fails(tmp_path):
    # Drop one required field at a time; the gate must fail and name it.
    from ingest_validate import FRONTMATTER_REQUIRED  # noqa: E402
    for field in FRONTMATTER_REQUIRED:
        text = re.sub(rf"^{field}:.*\n", "", COMPLETE_PDF, flags=re.MULTILINE)
        code, out = _run(_write(tmp_path, text, name=f"missing-{field}.md"))
        assert code == 1, f"{field} missing should fail: {out}"
        assert field in json.loads(out)["missing"], f"{field} not reported"


def test_empty_value_fails(tmp_path):
    # Present-but-empty must fail the same as absent.
    text = COMPLETE_PDF.replace('confidence: medium', 'confidence: ""')
    code, out = _run(_write(tmp_path, text))
    assert code == 1
    assert "confidence" in json.loads(out)["missing"]


def test_date_of_data_blank_fails(tmp_path):
    # A SILENT blank date_of_data still fails closed (the field must be deliberate).
    text = COMPLETE_PDF.replace('date_of_data: "2022"', 'date_of_data: ""')
    code, out = _run(_write(tmp_path, text))
    assert code == 1
    assert "date_of_data" in json.loads(out)["missing"]


def test_date_of_data_sentinel_passes_and_is_flagged(tmp_path):
    # An explicit "no collection date" sentinel is the canonical way to record absence:
    # it passes the gate AND is surfaced (date_of_data_sentinel: true) so the choice is auditable.
    from ingest_validate import DATE_OF_DATA_SENTINELS  # noqa: E402
    for sentinel in DATE_OF_DATA_SENTINELS:
        text = COMPLETE_PDF.replace('date_of_data: "2022"', f'date_of_data: "{sentinel}"')
        code, out = _run(_write(tmp_path, text, name=f"sentinel-{sentinel.replace('/', '-').replace(' ', '-')}.md"))
        assert code == 0, f"sentinel {sentinel!r} should pass: {out}"
        assert json.loads(out).get("date_of_data_sentinel") is True, f"{sentinel!r} not flagged: {out}"


def test_date_of_data_real_value_not_flagged_as_sentinel(tmp_path):
    # A real collection window (the COMPLETE_PDF "2022") passes WITHOUT the sentinel flag —
    # the flag is reserved for the explicit-absence case, not every value.
    code, out = _run(_write(tmp_path, COMPLETE_PDF))
    assert code == 0, out
    assert "date_of_data_sentinel" not in json.loads(out)


def test_web_source_without_original_path_passes(tmp_path):
    # Pure-web source (source_format=web) may omit original_path.
    text = COMPLETE_PDF.replace("source_format: pdf", "source_format: web")
    text = re.sub(r"^original_path:.*\n", "", text, flags=re.MULTILINE)
    code, out = _run(_write(tmp_path, text))
    assert code == 0, out


def test_local_only_source_url_none_sentinel_passes_and_is_flagged(tmp_path):
    # A genuinely local-only doc (internal PDF, no upstream URL) may declare source_url absent
    # with an explicit "none"-marker IF original_path is present. The pipeline permits a NULL
    # source_url for local-only docs (pipeline-core step 1); the gate must not fail-closed on a
    # state the pipeline allows. Surfaced (source_url_local_only: true) so the choice is auditable.
    from ingest_validate import SOURCE_URL_NONE_SENTINELS  # noqa: E402
    for sentinel in SOURCE_URL_NONE_SENTINELS:
        text = COMPLETE_PDF.replace(
            'source_url: "https://reports.example.com/clinic-access"',
            f'source_url: "{sentinel}"')
        safe = sentinel.replace('/', '-').replace(' ', '-')
        code, out = _run(_write(tmp_path, text, name=f"localonly-{safe}.md"))
        assert code == 0, f"local-only source_url {sentinel!r} (with original_path) should pass: {out}"
        assert json.loads(out).get("source_url_local_only") is True, f"{sentinel!r} not flagged: {out}"


def test_source_url_none_sentinel_without_original_path_still_fails(tmp_path):
    # The none-marker is ONLY valid for a local-only doc (original_path present). A web source
    # with no original_path claiming source_url "none" has no home for the source and must fail
    # closed — a none-marker is not a blanket opt-out of provenance.
    text = COMPLETE_PDF.replace("source_format: pdf", "source_format: web")
    text = re.sub(r"^original_path:.*\n", "", text, flags=re.MULTILINE)
    text = text.replace('source_url: "https://reports.example.com/clinic-access"',
                        'source_url: "none"')
    code, out = _run(_write(tmp_path, text))
    assert code == 1, out
    assert "source_url" in json.loads(out)["missing"]


def test_source_url_blank_still_fails(tmp_path):
    # A SILENT blank source_url still fails closed (must be a deliberate declaration, never empty),
    # even with original_path present. Only an explicit none-marker counts.
    text = COMPLETE_PDF.replace('source_url: "https://reports.example.com/clinic-access"',
                                'source_url: ""')
    code, out = _run(_write(tmp_path, text))
    assert code == 1, out
    assert "source_url" in json.loads(out)["missing"]


def test_real_source_url_not_flagged_local_only(tmp_path):
    # A real URL passes WITHOUT the local-only flag; the flag is reserved for the none-marker case.
    code, out = _run(_write(tmp_path, COMPLETE_PDF))
    assert code == 0, out
    assert "source_url_local_only" not in json.loads(out)


def test_pdf_source_without_original_path_fails(tmp_path):
    text = re.sub(r"^original_path:.*\n", "", COMPLETE_PDF, flags=re.MULTILINE)
    code, out = _run(_write(tmp_path, text))
    assert code == 1
    assert "original_path" in json.loads(out)["missing"]


def test_authors_not_required(tmp_path):
    # authors is an optional reader field; absence must NOT trip the gate.
    text = re.sub(r"^authors:.*\n", "", COMPLETE_PDF, flags=re.MULTILINE)
    code, out = _run(_write(tmp_path, text))
    assert code == 0, out


def test_missing_file_is_exit2(tmp_path):
    code, out = _run(tmp_path / "does-not-exist.md")
    assert code == 2


def test_no_fence_is_exit2(tmp_path):
    p = _write(tmp_path, "# just a body, no frontmatter\n")
    code, out = _run(p)
    assert code == 2


def test_multiline_value_is_exit2(tmp_path):
    # An indented/folded value is unsupported -> exit 2, never silently mis-parsed.
    text = COMPLETE_PDF.replace(
        'population: "Example Health member clinics"',
        'population:\n  - nested\n  - list',
    )
    code, out = _run(_write(tmp_path, text))
    assert code == 2


# --- parser unit tests (in-process) ---
import importlib.util  # noqa: E402


def _load():
    spec = importlib.util.spec_from_file_location("ingest_validate", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_parser_handles_quotes_ints_and_colons():
    v = _load()
    f = v._parse_frontmatter(COMPLETE_PDF)
    assert f["source_name"] == "Example Health 2023 Clinic Access Report"  # quotes stripped
    assert f["source_tier"] == "2"                                                 # bare int kept as str
    assert f["source_url"] == "https://reports.example.com/clinic-access"            # colon-in-value intact


def test_parser_strips_inline_comment():
    v = _load()
    f = v._parse_frontmatter(
        '---\nsource_format: pdf  # this is a comment\nstatus: ingested\n---\n'
    )
    assert f["source_format"] == "pdf"


def test_parser_skips_blank_and_comment_lines():
    v = _load()
    f = v._parse_frontmatter(
        '---\n# a comment line\n\nstatus: ingested\n---\n'
    )
    assert f == {"status": "ingested"}


# --- desync guard: required set must be a subset of the documented template fields ---
def test_required_fields_documented_in_template():
    v = _load()
    template_text = TEMPLATE.read_text(encoding="utf-8")
    documented = set(re.findall(r"^([a-z_]+):", template_text, flags=re.MULTILINE))
    required = set(v.FRONTMATTER_REQUIRED) | {"original_path"}
    undocumented = required - documented
    assert not undocumented, (
        f"frontmatter-check requires fields the parity template does not document: "
        f"{sorted(undocumented)}"
    )


# --- U7: date_published_precision must agree with the value + use a legal rung ---
# (parity-template.md:72-73 — previously prose-only, now enforced on BOTH arms.)

# A complete, valid single_draw row-json (every ROW_REQUIRED field + a scope-welded snippet).
def _single_draw_row(**overrides):
    row = {
        "source_name": "India Clinic Survey 2025",
        "source_tier": 3,
        "source_type": "secondary",
        "domain": "public-health",
        "confidence": "medium",
        "population": "Indian mobile gamers",
        "geography": "India",
        "date_published": "2025-06-01",
        "date_published_precision": "stated",
        "freshness_contract": "point_in_time",
        "status": "ingested",
        "snippet": "India saw 8.45M clinic visits across Indian outpatient clinics in FY 2024-25.",
    }
    row.update(overrides)
    return row


def _run_single_draw(row):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "frontmatter-check",
         "--capture-mode", "single_draw", "--row-json", json.dumps(row)],
        capture_output=True, text=True,
    )
    return proc.returncode, proc.stdout


def test_precision_full_date_stated_passes(tmp_path):
    # re_mined: stated precision with a full YYYY-MM-DD value passes.
    text = COMPLETE_PDF.replace('date_published: "2023"', 'date_published: "2023-05-01"')
    code, out = _run(_write(tmp_path, text))
    assert code == 0, out


def test_precision_year_only_stated_passes(tmp_path):
    # re_mined: year-only value with 'stated' precision is LEGAL (the doc stated only a year).
    # COMPLETE_PDF already has date_published "2023" + precision stated.
    code, out = _run(_write(tmp_path, COMPLETE_PDF))
    assert code == 0, out


def test_precision_illegal_rung_fails(tmp_path):
    # re_mined: a non-rung precision string is rejected, fail-closed.
    text = COMPLETE_PDF.replace("date_published_precision: stated",
                                "date_published_precision: exact")
    code, out = _run(_write(tmp_path, text))
    assert code == 1, out
    assert "problems" in json.loads(out)


def test_precision_year_borrowing_finer_rung_fails(tmp_path):
    # re_mined: bare-year value labelled 'pdf_metadata' borrows precision it cannot have.
    text = COMPLETE_PDF.replace("date_published_precision: stated",
                                "date_published_precision: pdf_metadata")
    # COMPLETE_PDF's date_published is "2023" (bare year).
    code, out = _run(_write(tmp_path, text))
    assert code == 1, out
    assert "problems" in json.loads(out)


def test_precision_single_draw_full_date_passes():
    # single_draw arm: legal value+rung passes.
    code, out = _run_single_draw(_single_draw_row())
    assert code == 0, out
    assert json.loads(out)["ok"] is True


def test_precision_single_draw_illegal_rung_fails():
    # single_draw arm: illegal rung rejected via the _val accessor (not .get().strip()).
    code, out = _run_single_draw(_single_draw_row(date_published_precision="day"))
    assert code == 1, out
    assert "problems" in json.loads(out)


def test_precision_single_draw_numeric_date_does_not_crash():
    # single_draw regression for the doc-review accessor finding: a JSON NUMBER date must not
    # raise AttributeError. 2024 as an int, precision pdf_metadata -> caught as a problem, not a crash.
    code, out = _run_single_draw(
        _single_draw_row(date_published=2024, date_published_precision="pdf_metadata"))
    assert code == 1, out
    payload = json.loads(out)
    assert "problems" in payload  # a clean exit-1 with a reason, never a traceback


def test_precision_single_draw_null_date_does_not_crash():
    # single_draw: a JSON null date must be handled by _val, surfacing as a missing field
    # (exit 1), never an AttributeError crash (which would be exit 1 with a traceback on stderr).
    code, out = _run_single_draw(_single_draw_row(date_published=None))
    assert code == 1, out
    # date_published is required, so it surfaces in `missing` before the precision check.
    assert "date_published" in json.loads(out).get("missing", [])


def test_precision_single_draw_expanded_year_borrowing_fails():
    # single_draw arm validates a DB-shaped row, where a year-only date is stored EXPANDED as
    # "YYYY-01-01" (the corpus form), NOT bare "YYYY". The guard must catch the expanded form too;
    # a guard matching only \d{4} was a no-op against real data. (Code-review finding #1.)
    code, out = _run_single_draw(
        _single_draw_row(date_published="2024-01-01", date_published_precision="pdf_metadata"))
    assert code == 1, out
    assert "problems" in json.loads(out)


def test_precision_single_draw_expanded_year_stated_passes():
    # The same expanded "YYYY-01-01" form with 'stated' is LEGAL (a real Jan-1 publication, or a
    # year-only date the source stated): only the pdf_metadata borrow is rejected, not the date.
    code, out = _run_single_draw(
        _single_draw_row(date_published="2024-01-01", date_published_precision="stated"))
    assert code == 0, out


# --- standalone runner (no pytest in the plugin venv; mirror test_single_draw_gate.py) ---
# Runs the precision + desync checks without pytest so they are executable in any python3.
# Tests are AUTO-DISCOVERED, not hand-listed: any module-level `test_precision_*` function (plus
# the desync guard) runs automatically. A new precision test cannot silently skip by being
# forgotten from a list. Fixtures are injected BY PARAMETER NAME (pytest-style), not by argument
# count, so a test taking a non-`tmp_path` fixture fails loudly rather than getting a stray Path.
if __name__ == "__main__":
    import inspect
    import tempfile

    failures = []

    def _check(name, fn):
        try:
            with tempfile.TemporaryDirectory() as d:
                kwargs = {}
                for pname in inspect.signature(fn).parameters:
                    if pname == "tmp_path":
                        kwargs[pname] = Path(d)
                    else:
                        raise AssertionError(
                            f"standalone runner only supports the 'tmp_path' fixture, "
                            f"got unsupported parameter {pname!r}")
                fn(**kwargs)
            print(f"  ok  {name}")
        except Exception as e:  # noqa: BLE001
            failures.append((name, e))
            print(f"FAIL  {name}: {e}")

    # Auto-discover: every test_precision_*, the source_url local-only / sentinel tests, the
    # date_of_data sentinel tests, plus the desync guard. Sorted for stable output. Any test that
    # takes only the tmp_path fixture (or no fixture) is runnable here; a test needing another
    # fixture fails loudly via _check rather than silently skipping.
    _PREFIXES = ("test_precision_", "test_local_only_", "test_source_url_",
                 "test_real_source_url_", "test_date_of_data_")
    discovered = sorted(
        (name, obj) for name, obj in globals().items()
        if callable(obj) and (name.startswith(_PREFIXES)
                              or name == "test_required_fields_documented_in_template"))

    print("frontmatter-check standalone checks (precision + source_url + date_of_data + desync):")
    for n, f in discovered:
        _check(n, f)

    if failures:
        print(f"\n{len(failures)} FAILED")
        sys.exit(1)
    print(f"\nall {len(discovered)} passed")

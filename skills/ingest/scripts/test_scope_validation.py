import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "ingest_validate.py"


def run(*args):
    # Confidential client slugs are user config; pin one synthetic slug for the test.
    env = dict(os.environ, LORE_CLIENT_SCOPES="acme-client")
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "validate-scope", *args],
        capture_output=True, text=True, env=env,
    )
    return proc.returncode, proc.stdout


def test_defaults_are_valid_and_normalized():
    # no flags = public + research; exit 0
    code, out = run()
    assert code == 0
    payload = json.loads(out)
    assert payload["client_scope"] is None
    assert payload["audience"] == "research"


def test_known_client_scope_and_audience_pass():
    code, out = run("--client-scope", "acme-client", "--audience", "internal-ops")
    assert code == 0
    payload = json.loads(out)
    assert payload["client_scope"] == "acme-client"
    assert payload["audience"] == "internal-ops"


def test_unknown_client_scope_fails_closed():
    code, out = run("--client-scope", "unlisted-client")
    assert code == 1
    assert "client_scope" in json.loads(out)["reason"]


def test_unknown_audience_fails_closed():
    code, out = run("--audience", "sales")
    assert code == 1
    assert "audience" in json.loads(out)["reason"]


def test_all_four_audiences_accepted():
    for aud in ("research", "internal-ops", "competitive-intel", "marketing"):
        code, _ = run("--audience", aud)
        assert code == 0, f"{aud} should be valid"


import sqlite3

SCHEMA = Path(__file__).resolve().parents[3] / "shared" / "schema.sql"


def test_schema_defines_source_stubs_with_expected_columns():
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA.read_text())
    cols = [r[1] for r in con.execute("PRAGMA table_info(source_stubs)").fetchall()]
    con.close()
    assert cols == [
        "id", "stub_name", "stub_url", "citing_doc", "notes",
        "client_scope", "audience", "resolved_at", "resolved_id",
    ]


def test_verify_schema_match_checks_source_stubs():
    # A fresh-from-schema DB must pass the source_stubs check too (exit 0).
    db = "/tmp/lore-stubs-verify.db"
    con = sqlite3.connect(db)
    con.executescript(SCHEMA.read_text())
    con.close()
    proc = subprocess.run(
        [sys.executable,
         str(Path(__file__).resolve().parent / "verify_schema_match.py"), db],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0
    assert "source_stubs" in proc.stdout


# --- tokens --gate tests (R7 token-budget gate) ---
import tempfile
import os


def run_tokens(path, *extra):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "tokens", str(path), *extra],
        capture_output=True, text=True,
    )
    return proc.returncode, proc.stdout


def _write_words(n):
    fd, p = tempfile.mkstemp(suffix=".txt")
    os.write(fd, ((("word " * 20) + "\n") * (n // 20 + 1)).encode())
    os.close(fd)
    return p


def test_tokens_gate_flag_is_accepted():
    # A small file under budget: --gate must be accepted and exit 0.
    p = _write_words(100)
    try:
        code, out = run_tokens(p, "--gate")
        assert code == 0
        payload = json.loads(out)
        assert payload["token_estimate"] is not None
    finally:
        os.unlink(p)


def test_tokens_gate_under_floor_exit0_false():
    p = _write_words(100)   # ~well under 80k tokens
    try:
        code, out = run_tokens(p, "--gate")
        assert code == 0
        assert json.loads(out)["over_budget"] is False
    finally:
        os.unlink(p)


def test_tokens_gate_over_floor_exit1_soft():
    # Build a file estimated > 80k tokens. ~400k words * 1.3 ~= 520k tokens, well over.
    p = _write_words(400_000)
    try:
        code, out = run_tokens(p, "--gate")
        assert code == 1
        payload = json.loads(out)
        assert payload["over_budget"] == "soft"
        assert payload["token_estimate"] > 80_000
    finally:
        os.unlink(p)


def test_tokens_without_gate_has_no_over_budget_key():
    # Back-compat: the same over-floor file WITHOUT --gate exits 0 and omits over_budget.
    p = _write_words(400_000)
    try:
        code, out = run_tokens(p)
        assert code == 0
        assert "over_budget" not in json.loads(out)
    finally:
        os.unlink(p)


def test_tokens_gate_missing_file_is_exit2_not_gate():
    # Usage error precedence: a missing file is exit 2 even with --gate.
    code, out = run_tokens("/tmp/does-not-exist-xyz.txt", "--gate")
    assert code == 2


# --- capture.py thin-render signal ---
import importlib.util

def _load_capture():
    cap_path = Path(__file__).resolve().parent / "capture.py"
    spec = importlib.util.spec_from_file_location("capture", cap_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def _load_validate():
    v_path = Path(__file__).resolve().parent / "ingest_validate.py"
    spec = importlib.util.spec_from_file_location("ingest_validate", v_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def _html(words, spa=False):
    body = " ".join(["word"] * words)
    marker = '<div id="root"></div>' if spa else ""
    return f"<html><body>{marker}<p>{body}</p></body></html>"

def test_thin_render_signal_fires_in_band_with_spa():
    cap = _load_capture()
    # 80 words (in [50,120)) + SPA markers -> faithful (exit 0) but flagged thin.
    payload, code = cap.classify("http://x", 200, "http://x", _html(80, spa=True), "body")
    assert code == 0
    assert payload.get("thin_render_signal") is True

def test_thin_render_signal_absent_without_spa():
    cap = _load_capture()
    payload, code = cap.classify("http://x", 200, "http://x", _html(80, spa=False), "body")
    assert code == 0
    assert "thin_render_signal" not in payload

def test_thin_render_signal_absent_when_healthy():
    cap = _load_capture()
    payload, code = cap.classify("http://x", 200, "http://x", _html(2000, spa=True), "body")
    assert code == 0
    assert "thin_render_signal" not in payload

def test_thin_render_below_band_still_fails_spa_no_body():
    cap = _load_capture()
    # 30 words (< 50) + SPA markers -> the existing spa_no_body FAILURE, signal does NOT fire.
    payload, code = cap.classify("http://x", 200, "http://x", _html(30, spa=True), "body")
    assert code == 1
    assert payload["failure"]["category"] == "spa_no_body"
    assert "thin_render_signal" not in payload


# --- reconcile sidecar page_count reuse ---
def test_reconcile_uses_sidecar_page_count():
    import tempfile, os, json as _json
    d = tempfile.mkdtemp()
    # A 3-page parity copy with anchors p1..p3, each with >=5 words after the anchor.
    parity = Path(d) / "src.md"
    parity.write_text(
        "(p1) alpha beta gamma delta epsilon\n"
        "(p2) alpha beta gamma delta epsilon\n"
        "(p3) alpha beta gamma delta epsilon\n",
        encoding="utf-8")
    sidecar = Path(d) / "src.paste.json"
    # total_words MUST equal the parity body word count (15 = 3 pages x 5 words, anchors
    # stripped) so the A.4 paste-landed check (body/baseline >= 0.90) PASSES and this test
    # isolates the A.1 page_count-reuse behavior. A mismatched baseline (e.g. 18) would make
    # A.4 fail (15/18 = 0.83 < 0.90) and the reconcile would exit 1 for an unrelated reason.
    sidecar.write_text(_json.dumps({"page_count": 3, "total_words": 15}), encoding="utf-8")
    # original has a .pdf suffix but does NOT exist on disk: if reconcile calls
    # _count_pdf_pages it would get None and FAIL A.1 closed. The sidecar page_count=3
    # must be used instead, yielding no contiguous gap and a passing reconcile.
    original = Path(d) / "src.pdf"
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "reconcile", str(original), str(parity),
         "--sidecar", str(sidecar)],
        capture_output=True, text=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["original_units"]["pages"] == 3   # came from the sidecar, not the (absent) PDF
    assert payload["coverage"]["largest_gap"] == 0
    assert proc.returncode == 0
    for f in (parity, sidecar):
        os.unlink(f)
    os.rmdir(d)


def test_reconcile_falls_back_to_count_pdf_pages_when_sidecar_lacks_page_count():
    # Spec item 4: when the sidecar has NO page_count (older sidecar), reconcile must fall
    # back to _count_pdf_pages on the real PDF. We build a real 3-page PDF with pymupdf
    # (the paste-pdf dependency, present in the venv) so the fallback returns 3.
    import tempfile, os, json as _json
    import pymupdf
    d = tempfile.mkdtemp()
    parity = Path(d) / "src.md"
    parity.write_text(
        "(p1) alpha beta gamma delta epsilon\n"
        "(p2) alpha beta gamma delta epsilon\n"
        "(p3) alpha beta gamma delta epsilon\n",
        encoding="utf-8")
    # sidecar deliberately OMITS page_count; total_words=15 keeps A.4 passing.
    sidecar = Path(d) / "src.paste.json"
    sidecar.write_text(_json.dumps({"total_words": 15}), encoding="utf-8")
    original = Path(d) / "src.pdf"
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page()
    doc.save(str(original))
    doc.close()
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "reconcile", str(original), str(parity),
         "--sidecar", str(sidecar)],
        capture_output=True, text=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["original_units"]["pages"] == 3   # came from _count_pdf_pages, sidecar had none
    assert proc.returncode == 0
    for f in (parity, sidecar, original):
        os.unlink(f)
    os.rmdir(d)


# --- _is_blocked_host (SSRF guard for reachability ping) ---
def test_blocked_host_loopback():
    v = _load_validate()
    assert v._is_blocked_host("http://127.0.0.1/x") is True
    assert v._is_blocked_host("http://localhost/x") is True

def test_blocked_host_link_local_metadata():
    v = _load_validate()
    assert v._is_blocked_host("http://169.254.169.254/latest/meta-data/") is True

def test_blocked_host_private_rfc1918():
    v = _load_validate()
    assert v._is_blocked_host("http://10.0.0.1/") is True
    assert v._is_blocked_host("http://192.168.1.1/") is True

def test_blocked_host_allows_public():
    v = _load_validate()
    assert v._is_blocked_host("https://example.com/whitepaper") is False

def test_blocked_host_unresolvable_is_blocked():
    v = _load_validate()
    # a name that does not resolve -> treat as blocked (fail closed; the ping would be dead anyway)
    assert v._is_blocked_host("http://no-such-host.invalid/") is True


# --- _classify_reachability (in-process, fake opener; no network) ---
import urllib.error

class _FakeResp:
    def __init__(self, code):
        self.status = code
    def close(self):
        pass

class _FakeOpener:
    """Stand-in for a urllib OpenerDirector. Scripts a response per HTTP method.
    `script` maps 'HEAD'/'GET' -> either an int status (returns _FakeResp) or an
    Exception instance to raise. Records calls so a test can assert it was never called."""
    def __init__(self, script):
        self.script = script
        self.calls = []
    def open(self, req, timeout=None):
        method = req.get_method()
        self.calls.append(method)
        outcome = self.script[method]
        if isinstance(outcome, Exception):
            raise outcome
        return _FakeResp(outcome)

def _http_error(code):
    return urllib.error.HTTPError("http://x", code, "msg", {}, None)

def test_reachability_live_2xx():
    v = _load_validate()
    op = _FakeOpener({"HEAD": 200})
    assert v._classify_reachability("https://example.com/x", opener=op) == "live"

def test_reachability_3xx_is_live_not_chased():
    v = _load_validate()
    # redirects disabled -> a 3xx surfaces as HTTPError; resource exists -> live, target not probed
    op = _FakeOpener({"HEAD": _http_error(302)})
    assert v._classify_reachability("https://example.com/x", opener=op) == "live"
    assert op.calls == ["HEAD"]  # never followed the redirect

def test_reachability_gated_403():
    v = _load_validate()
    op = _FakeOpener({"HEAD": _http_error(403)})
    assert v._classify_reachability("https://example.com/x", opener=op) == "gated"

def test_reachability_gated_429_407():
    v = _load_validate()
    assert v._classify_reachability("https://example.com/x",
                                    opener=_FakeOpener({"HEAD": _http_error(429)})) == "gated"
    assert v._classify_reachability("https://example.com/x",
                                    opener=_FakeOpener({"HEAD": _http_error(407)})) == "gated"

def test_reachability_dead_404():
    v = _load_validate()
    op = _FakeOpener({"HEAD": _http_error(404)})
    assert v._classify_reachability("https://example.com/x", opener=op) == "dead"

def test_reachability_5xx_is_dead():
    v = _load_validate()
    op = _FakeOpener({"HEAD": _http_error(503)})
    assert v._classify_reachability("https://example.com/x", opener=op) == "dead"

def test_reachability_urlerror_is_dead():
    v = _load_validate()
    op = _FakeOpener({"HEAD": urllib.error.URLError("timeout")})
    assert v._classify_reachability("https://example.com/x", opener=op) == "dead"

def test_reachability_405_retries_get_then_live():
    v = _load_validate()
    op = _FakeOpener({"HEAD": _http_error(405), "GET": 200})
    assert v._classify_reachability("https://example.com/x", opener=op) == "live"
    assert op.calls == ["HEAD", "GET"]

def test_reachability_405_both_methods_is_gated():
    v = _load_validate()
    op = _FakeOpener({"HEAD": _http_error(405), "GET": _http_error(405)})
    assert v._classify_reachability("https://example.com/x", opener=op) == "gated"

def test_reachability_blocked_host_never_calls_opener():
    v = _load_validate()
    op = _FakeOpener({"HEAD": 200})
    assert v._classify_reachability("http://127.0.0.1/x", opener=op) == "dead"
    assert op.calls == []  # host block fired before any request


import fitz  # pymupdf, venv-only

_XMP_TMPL = (
    '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/">'
    '{dc}'
    '</rdf:Description></rdf:RDF></x:xmpmeta>'
)

def _make_pdf(tmp_path, name, dc_source=None, uri=None, mailto=None):
    doc = fitz.open()
    page = doc.new_page()
    if uri:
        page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(0, 0, 100, 20), "uri": uri})
    if mailto:
        page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(0, 30, 100, 50), "uri": mailto})
    if dc_source is not None:
        doc.set_xml_metadata(_XMP_TMPL.format(dc=dc_source))
    p = tmp_path / name
    doc.save(str(p))
    doc.close()
    return str(p)

def test_extract_xmp_dc_source(tmp_path):
    v = _load_validate()
    pdf = _make_pdf(tmp_path, "a.pdf", dc_source="<dc:source>https://example.com/wp</dc:source>")
    url, origin = v._extract_source_url(pdf)
    assert url == "https://example.com/wp"
    assert origin == "xmp"

def test_extract_annotation_fallback(tmp_path):
    v = _load_validate()
    pdf = _make_pdf(tmp_path, "b.pdf", uri="https://example.com/report.pdf")
    url, origin = v._extract_source_url(pdf)
    assert url == "https://example.com/report.pdf"
    assert origin == "annotation"

def test_extract_xmp_wins_over_annotation(tmp_path):
    v = _load_validate()
    pdf = _make_pdf(tmp_path, "c.pdf",
                    dc_source="<dc:source>https://example.com/authored</dc:source>",
                    uri="https://example.com/inbody")
    url, origin = v._extract_source_url(pdf)
    assert url == "https://example.com/authored"
    assert origin == "xmp"

def test_extract_xmp_rdf_alt_default(tmp_path):
    v = _load_validate()
    dc = ('<dc:source><rdf:Alt>'
          '<rdf:li xml:lang="x-default">https://example.com/default</rdf:li>'
          '<rdf:li xml:lang="fr">https://example.com/fr</rdf:li>'
          '</rdf:Alt></dc:source>')
    pdf = _make_pdf(tmp_path, "d.pdf", dc_source=dc)
    url, origin = v._extract_source_url(pdf)
    assert url == "https://example.com/default"
    assert origin == "xmp"

def test_extract_none_when_empty(tmp_path):
    v = _load_validate()
    pdf = _make_pdf(tmp_path, "e.pdf")
    url, origin = v._extract_source_url(pdf)
    assert url is None
    assert origin is None

def test_extract_drops_non_http(tmp_path):
    v = _load_validate()
    pdf = _make_pdf(tmp_path, "f.pdf", mailto="mailto:hi@example.com")
    url, origin = v._extract_source_url(pdf)
    assert url is None
    assert origin is None


def run_source_url(path, *extra):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "source-url", path, *extra],
        capture_output=True, text=True,
    )
    return proc.returncode, proc.stdout

def test_source_url_cmd_xmp(tmp_path):
    pdf = _make_pdf(tmp_path, "g.pdf", dc_source="<dc:source>https://example.com/wp</dc:source>")
    code, out = run_source_url(pdf)
    assert code == 0
    payload = json.loads(out)
    assert payload["source_url"] == "https://example.com/wp"
    assert payload["source_url_origin"] == "xmp"
    assert payload["reachability"] == "unchecked"  # no --ping

def test_source_url_cmd_none(tmp_path):
    pdf = _make_pdf(tmp_path, "h.pdf")
    code, out = run_source_url(pdf)
    assert code == 0
    payload = json.loads(out)
    assert payload["source_url"] is None
    assert payload["source_url_origin"] is None
    assert payload["reachability"] == "unchecked"

def test_source_url_cmd_missing_file():
    code, out = run_source_url("/no/such/file.pdf")
    assert code == 2

def test_source_url_cmd_non_pdf(tmp_path):
    txt = tmp_path / "x.txt"
    txt.write_text("hello")
    code, out = run_source_url(str(txt))
    assert code == 2

def test_source_url_cmd_ping_without_url_stays_unchecked(tmp_path):
    # --ping but no URL in the PDF -> no network, reachability stays 'unchecked'
    pdf = _make_pdf(tmp_path, "i.pdf")
    code, out = run_source_url(pdf, "--ping")
    assert code == 0
    assert json.loads(out)["reachability"] == "unchecked"

def test_source_url_cmd_ping_blocked_url_is_dead(tmp_path):
    # End-to-end CLI ping against a loopback URL: the SSRF guard blocks it before any
    # network call, so reachability is 'dead' (no request leaves the process).
    pdf = _make_pdf(tmp_path, "j.pdf", uri="http://127.0.0.1/secret")
    code, out = run_source_url(pdf, "--ping")
    assert code == 0
    payload = json.loads(out)
    assert payload["source_url"] == "http://127.0.0.1/secret"
    assert payload["source_url_origin"] == "annotation"
    assert payload["reachability"] == "dead"

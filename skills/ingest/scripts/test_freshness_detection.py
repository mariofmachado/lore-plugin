#!/usr/bin/env python3
"""Phase 4 detection tests for capture.py freshness/legal logic (no network).

Covers:
  - detect_legal: primary-legal hosts flagged; commentary/vendor NOT flagged.
  - propose_contract: URL -> point_in_time; archive host -> frozen; URL never auto-frozen.
  - canonical_url normalization (host lowercase, strip query/fragment/trailing slash).
  - ledger append + idempotent lookup; corrupt ledger fails LOUD.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("capture", HERE / "capture.py")
cap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cap)

passed = 0
failed = 0


def _json_ok(line):
    try:
        json.loads(line)
        return True
    except json.JSONDecodeError:
        return False


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"{name} [PASS]")
    else:
        failed += 1
        print(f"{name} [FAIL] {detail}")


# --- detect_legal: primary-legal MUST flag ---
# Two refusal classes:
#   (a) pure-legal HOST -> refuse on host alone (the host only serves statutes/regs/opinions).
#   (b) generic/agency gov host + a legal PATH/NUMBER signal -> refuse (mixed-content hosts
#       like ftc.gov publish both rules AND non-legal reports; only the legal paths refuse).
legal_true = [
    # (a) pure-legal hosts (host alone)
    "https://www.congress.gov/bill/118th-congress/house-bill/1",
    "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:32016R0679",
    "https://www.legislation.gov.uk/ukpga/2018/12/contents",
    "https://www.supremecourt.gov/opinions/23pdf/22-1008_1234.pdf",
    "https://www.govinfo.gov/app/details/USCODE-2022-title15",
    # (b) generic/agency host + legal path signal
    "https://www.ftc.gov/legal-library/browse/rules",          # FTC primary rule text
    "https://www.sec.gov/rules/final/2023/33-11234.pdf",        # SEC final rule
    "https://oag.ca.gov/system/files/statute/ccpa-text.pdf",    # state-AG statute TEXT (path signal)
]
for u in legal_true:
    is_legal, sig = cap.detect_legal(u)
    check(f"legal flagged: {u[:48]}", is_legal, f"signal={sig}")

# --- detect_legal: commentary / vendor / NON-LEGAL GOV MUST NOT flag ---
legal_false = [
    "https://www.nngroup.com/articles/usability-101/",
    "https://stripe.com/pricing",
    "https://www.shopify.com/blog/conversion-rate-optimization",
    "https://example-lawfirm.com/blog/what-the-gdpr-ruling-means",
    # non-legal government content the corpus WANTS (generic .gov host, no legal path):
    "https://www.census.gov/data/tables/2023/demo.html",
    "https://www.nist.gov/publications/benchmark-report",
    "https://www.nasa.gov/news/releases/2024",
    "https://www.gov.uk/browse/driving",
    "https://oag.ca.gov/privacy/ccpa",  # agency guidance ABOUT a law (commentary), not statute text
    "https://transit.dot.gov/about",
]
for u in legal_false:
    is_legal, sig = cap.detect_legal(u)
    check(f"NOT flagged (commentary/vendor/non-legal-gov): {u[:48]}", not is_legal, f"signal={sig}")

# --- 012: PATH-only and NUMBER-only deciding branches on a NON-GOV host ---
# Every (a)/(b) positive above is decided by the host branch. These prove the two fallback
# signals actually decide an outcome on their own, off any gov host (refusal path 3).
# DECISION (recorded): KEEP LEGAL_NUMBER_RE. It is the ONLY signal that refuses a non-gov host
# republishing statute text identified by a CELEX/USC/public-law NUMBER with no strong path
# token (e.g. a mirror serving "CELEX:32016R0679" in the title). PATH and NUMBER stay separate:
# a path token (/case-law) and a citation number are independent signals, not redundant.

# NUMBER-only: non-gov host, no strong path, CELEX number lives in the TITLE.
is_legal_num, sig_num = cap.detect_legal("https://statutes-mirror.example.com/doc/9f3",
                                         title="Consolidated text CELEX:32016R0679")
check("012: NUMBER-only positive decides on non-gov host (CELEX in title)", is_legal_num, sig_num)

# PATH-only: non-gov host, STRONG path token (/case-law/), no number anywhere.
is_legal_path, sig_path = cap.detect_legal("https://reports.example.org/case-law/2019/ruling")
check("012: PATH-only positive decides on non-gov host (/case-law/ strong path)",
      is_legal_path, sig_path)

# Loose-path negatives: vendor paths that LOOK legal must NOT trip path 3 off a non-gov host
# (only the STRONG subset is honored off-gov; /rules|/final are agency-only).
for u in [
    "https://vendor.example.com/billing/invoices",      # /billing/ != /bill/
    "https://agency.example.com/blog/case-studies",     # case-studies != case-law
    "https://saas.example.com/rules/engine",            # broad /rules/ not honored off gov
]:
    il, s = cap.detect_legal(u)
    check(f"012: loose vendor path NOT flagged off-gov: {u[:48]}", not il, f"signal={s}")

# --- propose_contract ---
pc = cap.propose_contract("https://www.shopify.com/blog/conversion")
check("live URL -> point_in_time", pc.get("freshness_contract") == "point_in_time", str(pc))
check("live URL never auto-frozen", pc.get("freshness_contract") != "frozen", str(pc))
pc_arch = cap.propose_contract("https://web.archive.org/web/2020/https://x.com/a")
check("archive host -> frozen", pc_arch.get("freshness_contract") == "frozen", str(pc_arch))

# --- canonical_url ---
c1 = cap.canonical_url("HTTPS://WWW.Example.COM/Path/?q=1#frag")
c2 = cap.canonical_url("https://www.example.com/Path")
check("canonical lowercases host + strips query/fragment/trailing-slash", c1 == c2,
      f"{c1!r} != {c2!r}")

# 011: trivial variants of ONE legal doc MUST collapse to a single key, else a re-point with
# a different scheme/port/encoding/casing would silently bypass the ledger and re-open the wall.
base = cap.canonical_url("https://www.congress.gov/bill/HR-1")
variants = {
    "http (vs https)":        "http://www.congress.gov/bill/HR-1",
    "default https port":     "https://www.congress.gov:443/bill/HR-1",
    "default http port":      "http://www.congress.gov:80/bill/HR-1",
    "userinfo prefix":        "https://user:pw@www.congress.gov/bill/HR-1",
    "percent-encoded path":   "https://www.congress.gov/bill/HR%2D1",
    "path case":              "https://www.congress.gov/bill/hr-1",
    "trailing slash":         "https://www.congress.gov/bill/HR-1/",
}
for label, v in variants.items():
    cv = cap.canonical_url(v)
    check(f"011: variant collapses to one key ({label})", cv == base, f"{cv!r} != {base!r}")

# a genuinely DIFFERENT doc (non-default port, different path) must NOT collapse.
check("011: distinct doc keeps a distinct key",
      cap.canonical_url("https://www.congress.gov:8443/bill/HR-2") != base)

# --- ledger append + idempotent lookup ---
with tempfile.TemporaryDirectory() as d:
    led = Path(d) / "excluded.log.jsonl"
    u = "https://www.congress.gov/bill/1"
    check("empty-ledger lookup is None", cap.ledger_lookup(str(led), u) is None)
    cap.ledger_append(str(led), u, "www.congress.gov", "primary legal host")
    found = cap.ledger_lookup(str(led), u)
    check("appended URL is found", found is not None and found.get("host") == "www.congress.gov",
          str(found))

    # 008: a torn TRAILING line is tolerated (interrupted append must not brick the wall).
    # The valid record above must still be found; the partial tail is skipped, not raised.
    with led.open("a", encoding="utf-8") as fh:
        fh.write("{not valid json, torn append")  # no newline: a partial final write
    tolerated = cap.ledger_lookup(str(led), u)
    check("008: torn trailing line tolerated, prior record still found",
          tolerated is not None and tolerated.get("host") == "www.congress.gov", str(tolerated))

    # 008: a malformed line FOLLOWED BY a valid line is mid-file corruption -> fail LOUD.
    led.write_text('{bad middle line\n{"canonical_url":"x","host":"h"}\n')
    raised = False
    try:
        cap.ledger_lookup(str(led), u)
    except json.JSONDecodeError:
        raised = True
    check("008: malformed line before a valid line still fails loud", raised)

# 008: concurrent appends serialize under the lock -> no interleaved/lost lines.
with tempfile.TemporaryDirectory() as d:
    led = Path(d) / "concurrent.log.jsonl"
    N = 25
    threads = [threading.Thread(
        target=cap.ledger_append,
        args=(str(led), f"https://www.congress.gov/bill/{i}", "www.congress.gov", f"r{i}"))
        for i in range(N)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    lines = [ln for ln in led.read_text(encoding="utf-8").splitlines() if ln.strip()]
    parsed_ok = all(_json_ok(ln) for ln in lines)
    check("008: concurrent appends produce N intact, non-interleaved lines",
          len(lines) == N and parsed_ok, f"lines={len(lines)} parsed_ok={parsed_ok}")

# --- R-LEGAL is opt-in: off by default, on only via config.json ---
def _run_gate(config):
    """Run cmd_url on a statute URL with render() stubbed; return (exit_code, payload)."""
    with tempfile.TemporaryDirectory() as home:
        if config is not None:
            (Path(home) / "config.json").write_text(json.dumps(config))
        driver = (
            "import importlib.util, sys\n"
            f"s = importlib.util.spec_from_file_location('capture', {str(HERE / 'capture.py')!r})\n"
            "c = importlib.util.module_from_spec(s); s.loader.exec_module(c)\n"
            "def stop(url): raise RuntimeError('render reached')\n"
            "c.render = stop\n"
            f"sys.argv = ['capture', 'url', 'https://www.congress.gov/bill/1', '--ledger', {home + '/x.jsonl'!r}]\n"
            "c.main()\n")
        proc = subprocess.run([sys.executable, "-c", driver], capture_output=True, text=True,
                              env=dict(os.environ, LORE_HOME=home))
        return proc.returncode, proc.stdout


for label, cfg in [("no config", None), ("key absent", {"client_scopes": []}),
                   ("key false", {"exclude_primary_legal": False})]:
    rc, out = _run_gate(cfg)
    check(f"legal opt-in: {label} -> statute reaches render", rc == 1 and "render reached" in out,
          f"rc={rc} out={out}")
rc, out = _run_gate({"exclude_primary_legal": True})
check("legal opt-in: enabled -> statute refused before render", rc == 3 and "R-LEGAL" in out,
      f"rc={rc} out={out}")

# 010 + 009: the single _emit_legal_exclusion helper builds the R-LEGAL refusal shape; the
# post-redirect call (final_url set) annotates the signal + carries final_url. It exits 3, so
# run it in a child process and inspect the JSON payload + exit code.
with tempfile.TemporaryDirectory() as d:
    led = str(Path(d) / "emit.log.jsonl")
    driver = (
        "import importlib.util,sys,json;"
        f"spec=importlib.util.spec_from_file_location('c', {str(HERE / 'capture.py')!r});"
        "c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c);"
        f"c._emit_legal_exclusion({led!r}, 'https://x.com/a', 'sig', "
        "final_url='https://www.congress.gov/bill/1')"
    )
    proc = subprocess.run([sys.executable, "-c", driver], capture_output=True, text=True)
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    exc = out.get("excluded", {})
    check("010/009: helper exits 3 with R-LEGAL category + route_to",
          proc.returncode == 3 and exc.get("category") == "R-LEGAL"
          and exc.get("route_to") == "outside-lore", f"rc={proc.returncode} out={out}")
    check("010/009: post-redirect payload carries final_url + annotated signal",
          out.get("final_url") == "https://www.congress.gov/bill/1"
          and "after redirect" in exc.get("signal", ""), str(out))
    # the refusal was recorded against the FINAL (legal) url -> idempotent re-point is refused
    relooked = cap.ledger_lookup(led, "https://www.congress.gov/bill/1")
    check("009: post-redirect refusal recorded in ledger (idempotent on final url)",
          relooked is not None, str(relooked))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)

#!/usr/bin/env python3
"""Phase 4 detection tests for capture.py freshness/legal logic (no network).

Covers:
  - detect_legal: primary-legal hosts flagged; commentary/vendor NOT flagged.
  - propose_contract: URL -> point_in_time; archive host -> frozen; URL never auto-frozen.
"""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("capture", HERE / "capture.py")
cap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cap)

passed = 0
failed = 0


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
#   (a) pure-legal HOST -> flag on host alone (the host only serves statutes/regs/opinions).
#   (b) generic/agency gov host + a legal PATH/NUMBER signal -> flag (mixed-content hosts
#       like ftc.gov publish both rules AND non-legal reports; only the legal paths flag).
legal_true = [
    # (a) pure-legal hosts (host alone)
    "https://www.congress.gov/bill/118th-congress/house-bill/1",
    "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:32016R0679",
    "https://www.legislation.gov.uk/ukpga/2018/12/contents",
    "https://www.supremecourt.gov/opinions/23pdf/22-1008_1234.pdf",
    "https://www.govinfo.gov/app/details/USCODE-2022-title15",
    # (b) generic/agency host + legal path signal
    "https://www.law.cornell.edu/supremecourt/text/467/837",   # court opinion on a .edu host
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

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)

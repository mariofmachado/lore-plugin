#!/usr/bin/env python3
"""ingest-validate: deterministic checks for /lore:ingest.

The model must NOT eyeball these. Each subcommand prints JSON to stdout and uses
the exit code as the pass/fail signal the SKILL.md branches on:
  0 = OK / proceed
  1 = mismatch or validation failure (SKILL.md must handle, not ignore)
  2 = usage / unexpected error

Subcommands (see the plan's "Bundled validation script" section):
  hash <path> [--basis raw|text]   content hash for R2 dedup/drift
  canonical-url <url>              normalized dedup key (denylist-only param strip)
  find-source <url> [--db p]       R2 lookup: rows already ingested from this URL
  slug <name>                      sanitized slug (R4 original<->parity contract)
  reconcile <original> <parity.md> Gate A capture-reconciliation tally
  tokens <path>                    token/char estimate for the R7 budget gate
  paste-pdf <path> [--sidecar p]   native-first (pNN)-anchored markdown paste (R1 floor)
  pubdate <path>                   PDF /CreationDate -> ISO date + T11 bounds verdict (publication-date rung 2)
  snapshot-check <path>            T3/T6 gate: snapshot file present + non-empty before teardown
  source-url <path> [--ping]       upstream URL from PDF XMP/annotations (+ reachability ping)
  frontmatter-check <parity.md>    step-6 gate (re_mined): required parity frontmatter present+non-empty
  frontmatter-check --capture-mode single_draw --row-json <json>
                                   step-6 gate (single_draw): validate the ROW + scope-token presence
                                   (NOT a weld proof; emits weld="unverified")
  validate-capture-mode --capture-mode <m>  fail-closed routing-value gate (single_draw|re_mined)
"""

import argparse
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import socket
import sys
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

# --- shared constants ----------------------------------------------------------

# DENYLIST-only tracking params (R2 canonical-url). Keep any UNKNOWN param: a false
# strip silently merges two distinct sources, which is the wrong-year bypass re-opening.
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "utm_id", "utm_reader", "utm_name", "utm_social", "utm_social-type",
    "fbclid", "gclid", "dclid", "gbraid", "wbraid", "msclkid", "yclid",
    "mc_eid", "mc_cid", "igshid", "ref", "ref_src", "cmpid", "_hsenc", "_hsmi",
}

# Windows reserved device names: a slug equal to one (incl. with .md) is unsafe.
WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}

SLUG_MAX_LENGTH = 64
SIMHASH_BITS = 64
# pubdate (T11) sanity bounds. A publication date outside these is REJECTED so it can
# never be stamped 'stated'/'pdf_metadata' (it demotes to the next fallback rung). The
# floor is the PDF-spec era; the ceiling is today + 1 day of clock slack. These bounds
# are the machine-verified evidence that binds the otherwise-forgeable model-supplied
# "stated" date (validation-gate forgeable-signals learning).
PUBDATE_MIN_YEAR = 1990
PUBDATE_FUTURE_SLACK_DAYS = 1
# paste-pdf: whole-doc words below this (after the OCR fallback) → route to R10.
PASTE_EMPTY_TOTAL_WORDS = 10
# paste-pdf PASS 3 (native-text rescue). to_markdown() can classify a page's TEXT spans as
# image content and emit "picture ... intentionally omitted" instead of the words, even though
# the page has a perfectly good native text layer. Observed 2026-07-29 on a 28-page interim
# report: 25 of 28 pages under-extracted (1,947 md words vs 8,380 raw), and NEITHER existing
# guard fired — the w==0 OCR trigger never matched (page furniture left 8-20 words/page) and the
# whole-doc PASTE_EMPTY_TOTAL_WORDS=10 floor was cleared 195x over while ~77% of the document was
# missing. OCR is NOT the recovery here (forced OCR returned FEWER words: 14/2/3 vs 766/354/243);
# the fix is to fall back to pymupdf's own get_text("text") for the affected pages.
PASTE_RESCUE_RATIO = 0.60     # a page whose md words < 60% of its raw-text words is under-extracted
PASTE_RESCUE_MIN_RAW_WORDS = 20   # ...but only judge pages with enough raw text to be meaningful
# NEAR-MISS band. 0.60 was chosen from ONE document (a 28-page interim report) where the distribution was bimodal:
# broken pages clustered at 0.02-0.28, healthy ones >=0.71. A later corpus-wide measurement
# (2026-07-29, 737 judged pages) showed 3.5% of pages land in 0.50-0.75 — including 14 pages of
# a 41-page report that ARE under-extracted but sit just above the cut and are therefore NOT
# rescued. Rather than silently pick a tighter number on one document's evidence, pages in
# [PASTE_RESCUE_RATIO, PASTE_RESCUE_NEAR_MISS) are reported as `near_miss_pages[]` so the
# operator sees the judgment call instead of inheriting it. Do NOT auto-rescue this band:
# raising the cut trades false negatives for discarded-good-markdown false positives, and that
# trade needs evidence, not a guess.
PASTE_RESCUE_NEAR_MISS = 0.80
# A.6 CLEAN REVIEW (independent-baseline coverage). A.4 compares the parity body against the
# sidecar's total_words — but the sidecar is written BY the same paste that may have failed, so a
# broken extraction produces a broken baseline and A.4 passes a self-consistent lie. Observed
# 2026-07-29: one paste lost ~77% of the document and A.4 could not have caught it, because the
# 1,947-word baseline WAS the defect. A.6 re-derives the word count from the ORIGINAL by a DIFFERENT
# code path (pymupdf get_text) and compares the parity body against THAT. A cached/derived baseline
# can never audit the extraction that produced it; only an independent read of the source can.
CLEAN_REVIEW_MIN_PCT = 0.85   # parity body words < 85% of the INDEPENDENT raw-text count FAILS
# reconcile coverage gate (A.1 + A.4):
COVERAGE_MIN_GAP_RUN = 3      # A.1: a run of ≥3 consecutive claimed pages with zero anchors FAILS
ANCHOR_MIN_WORDS = 5          # A.1: a (pN) anchor counts as real coverage only if ≥5 words follow it
                              # (binds the anchor to pasted content; a bare (p1-41) line claims nothing)
PASTE_LANDED_PCT = 0.90       # A.4: parity prose < 90% of the paste-pdf total_words baseline FAILS

# Non-blocking paste-pdf signals (advisory, like capture.py's thin_render_signal — they do NOT
# change the exit code). 5A reflow_suspect: a print-to-PDF of a scrolling web page is 1-2 logical
# pages with an enormous words-per-page (one was a single ~65,500px page); it tempts a
# de-reflowed clean paste that then fails A.4 — the signal says paste the RAW floor first.
REFLOW_SUSPECT_MAX_PAGES = 2
REFLOW_SUSPECT_WORDS_PER_PAGE = 4000
# 5B preview_pdf: a publisher "section snippets" PDF (ScienceDirect/Elsevier) extracts cleanly but
# truncates every body section at an access wall, with the RESULTS absent — full text in costume.
# Flag when access-wall markers are present AND the body is short (a short paper is plausible, so
# markers alone aren't enough; markers + short body is the tell). See learnings.md 2026-06-10.
PREVIEW_PDF_MAX_WORDS = 5000
PREVIEW_PDF_MARKERS = (
    "purchase pdf", "organizational access", "section snippets",
    "get full-text access", "get access to the full", "buy this article",
    "check access", "rent this article",
)
# tessdata location for the paste-pdf OCR fallback; verified present at the homebrew path.
# Set before pymupdf.layout/pymupdf4llm import so OCR can find the language data. Use a
# truthiness check, not setdefault: a shell that exports TESSDATA_PREFIX="" (empty) would
# otherwise leave OCR unable to find eng.traineddata and silently route scans to R10.
if not os.environ.get("TESSDATA_PREFIX") and os.path.isdir("/opt/homebrew/share/tessdata"):
    os.environ["TESSDATA_PREFIX"] = "/opt/homebrew/share/tessdata"
# R7 char/word heuristic fallback (no live token API in the script). ~1 token per 4
# chars is the standard English approximation; word*1.3 cross-checks it.
CHARS_PER_TOKEN = 4.0
TOKENS_PER_WORD = 1.3

# R7 token-budget gate floor. A single source whose estimate exceeds this is STOPPED
# (the --gate mode exits 1 with over_budget="soft") so the human decides proceed-or-defer
# before the expensive Opus transcription runs. There is NO hard ceiling: transcription is
# a verbatim mechanical paste, not a context-bound reasoning pass, so the floor guards
# chart-patch judgment + long-context hygiene, not a context-window wall.
R7_TOKEN_FLOOR = 80_000


def _emit(payload, code=0):
    print(json.dumps(payload, ensure_ascii=False))
    sys.exit(code)


def _is_blocked_host(url):
    """True if url's host is loopback/private/link-local/non-global, or unresolvable.
    Defends the --ping reachability check against SSRF: the URL comes from an UNTRUSTED PDF,
    so a ping must never probe internal services (e.g. the cloud metadata IP 169.254.169.254).
    Fail closed: an unresolvable host returns True (blocked)."""
    try:
        host = urlparse(url).hostname
    except Exception:
        return True
    if not host:
        return True
    # Resolve to every address; ANY non-global address blocks the host.
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        return True  # unresolvable -> blocked (fail closed)
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return True
        if not ip.is_global:
            return True
    return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Disable redirect following: redirect_request returning None makes urllib raise
    HTTPError for the 3xx instead of chasing the target. A 3xx then classifies as 'live'
    (resource exists) without probing the redirect destination (SSRF + cross-version
    HEAD-redirect-quirk defense)."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def _default_opener():
    return urllib.request.build_opener(_NoRedirect())

def _gated_code(code):
    return code in (401, 403, 407, 429)

def _classify_one(opener, url, method):
    """Issue ONE request with the given method; return ('live'|'gated'|'dead'|'retry-get')."""
    req = urllib.request.Request(url, method=method)
    try:
        resp = opener.open(req, timeout=5)
        try:
            resp.close()
        except Exception:
            pass
        return "live"  # 2xx
    except urllib.error.HTTPError as e:
        code = e.code
        if 300 <= code < 400:
            return "live"  # redirect disabled: resource exists, not chased
        if code in (405, 501):
            return "retry-get" if method == "HEAD" else "gated"
        if _gated_code(code):
            return "gated"
        if code in (404, 410) or 500 <= code < 600:
            return "dead"
        return "dead"  # any other 4xx -> not fetchable
    except urllib.error.URLError:
        return "dead"  # DNS / timeout / connection refused / TLS
    except Exception:
        return "dead"  # never raise out of the classifier

def _classify_reachability(url, opener=None):
    """Return 'live'|'gated'|'dead' for url. opener is injectable for in-process testing;
    defaults to the hardened no-redirect opener. Blocks private/loopback hosts FIRST. NEVER
    raises (worst case 'dead')."""
    if _is_blocked_host(url):
        return "dead"
    if opener is None:
        opener = _default_opener()
    verdict = _classify_one(opener, url, "HEAD")
    if verdict == "retry-get":
        verdict = _classify_one(opener, url, "GET")
    return verdict


@contextlib.contextmanager
def _stdout_to_stderr():
    """Redirect fd 1 to fd 2 for the duration of the block. pymupdf4llm prints OCR
    progress banners ("=== Document parser messages ===") to stdout, which would
    corrupt the JSON-only stdout contract; route that chatter to stderr instead."""
    sys.stdout.flush()
    saved = os.dup(1)
    try:
        os.dup2(2, 1)
        yield
    finally:
        sys.stdout.flush()
        os.dup2(saved, 1)
        os.close(saved)


# --- normalize + hash (R2) -----------------------------------------------------

def normalize_text(text):
    """Stable normalization so re-rendering the same page hashes identically:
    NFC unicode-normalize, strip, collapse all whitespace runs to single spaces."""
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _tokenize_for_simhash(text):
    return re.findall(r"\w+", text.lower())


def simhash64(text):
    """64-bit SimHash over word tokens. Hamming distance between two SimHashes scales
    with edit magnitude, which is what 'is this basically the same doc' needs (SHA flips
    completely on one token)."""
    tokens = _tokenize_for_simhash(text)
    if not tokens:
        return 0
    vector = [0] * SIMHASH_BITS
    for token in tokens:
        h = int.from_bytes(
            hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest(), "big"
        )
        for bit in range(SIMHASH_BITS):
            vector[bit] += 1 if (h >> bit) & 1 else -1
    out = 0
    for bit in range(SIMHASH_BITS):
        if vector[bit] > 0:
            out |= (1 << bit)
    return out


def cmd_hash(args):
    path = Path(args.path)
    if not path.is_file():
        _emit({"error": f"not a file: {path}"}, 2)
    if args.basis == "raw":
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        _emit({"content_hash": digest, "hash_basis": "raw", "simhash": None})
    # text basis: normalize first, then sha256 + simhash
    raw = path.read_text(encoding="utf-8", errors="replace")
    norm = normalize_text(raw)
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()
    _emit({
        "content_hash": digest,
        "hash_basis": "text",
        "simhash": str(simhash64(norm)),
    })


# --- canonical url (R2 dedup key) ----------------------------------------------

def _canonical(url):
    try:
        from w3lib.url import canonicalize_url
    except ImportError:
        _emit({"error": "w3lib not installed (pip install w3lib)"}, 2)
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, urljoin

    # w3lib handles percent-encoding normalization + query sort; resolve dot-segments
    # ourselves (urljoin against the base collapses /a/../b/ -> /b/).
    base = canonicalize_url(url)
    parts = urlsplit(base)
    if "/." in parts.path:
        resolved_path = urlsplit(urljoin(base, parts.path)).path
        parts = parts._replace(path=resolved_path)
    scheme = parts.scheme.lower()
    host = parts.hostname or ""
    if host.startswith("www."):
        host = host[4:]
    # drop default ports
    port = parts.port
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        host = f"{host}:{port}"
    # denylist-only param strip; keep unknown params
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() not in TRACKING_PARAMS]
    kept.sort()
    query = urlencode(kept)
    return urlunsplit((scheme, host, parts.path or "/", query, ""))  # drop fragment


def cmd_canonical_url(args):
    _emit({"original": args.url, "canonical": _canonical(args.url)})


def cmd_find_source(args):
    """R2 lookup. source_url is stored as given, so canonicalize BOTH sides to compare."""
    import sqlite3
    home = os.path.expanduser(os.environ.get("LORE_HOME", "~/lore"))
    db = args.db or os.environ.get("LORE_DB") or os.path.join(home, "lore.db")
    key = _canonical(args.url)
    con = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT id, source_name, source_url, content_hash, hash_basis, simhash, "
                       "parity_file_path, status FROM sources WHERE source_url LIKE 'http%'")
    _emit({"canonical": key,
           "matches": [dict(r) for r in rows if _canonical(r["source_url"]) == key]})


# --- slug (R4) -----------------------------------------------------------------

def cmd_slug(args):
    try:
        from slugify import slugify
    except ImportError:
        _emit({"error": "python-slugify not installed"}, 2)
    raw = args.name
    slug = slugify(raw, max_length=SLUG_MAX_LENGTH, word_boundary=True)
    if not slug:  # all-punctuation / CJK stripped to nothing
        slug = "untitled-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
    stem = slug.split(".")[0]
    if stem in WINDOWS_RESERVED:
        slug = "_" + slug
    _emit({"input": raw, "slug": slug})


# --- reconcile (Gate A capture tally) ------------------------------------------

def _count_pdf_pages(path):
    """Authoritative PDF page count. pymupdf is the paste-pdf dependency and is present
    in the venv (pypdf is NOT), so try it first; fall back to pypdf, then a raw-bytes
    regex. The regex is a last resort — it miscounts compressed/object-stream PDFs — so
    a None return must fail the coverage gate CLOSED, never pass it open."""
    try:
        import pymupdf
        return pymupdf.open(str(path)).page_count
    except Exception:
        pass
    try:
        from pypdf import PdfReader
        return len(PdfReader(str(path)).pages)
    except Exception:
        pass
    data = path.read_bytes()
    pages = len(re.findall(rb"/Type\s*/Page[^s]", data))
    return pages or None


_DC = "{http://purl.org/dc/elements/1.1/}"
_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
_XMLNS = "{http://www.w3.org/XML/1998/namespace}"

def _http_url_or_none(candidate):
    """Return candidate if it is an http(s) URL, else None."""
    if not candidate:
        return None
    candidate = candidate.strip()
    try:
        scheme = urlparse(candidate).scheme.lower()
    except Exception:
        return None
    return candidate if scheme in ("http", "https") else None

def _dc_source_from_xmp(xmp):
    """Parse dc:source from a raw XMP string. Handles a plain literal AND an rdf:Alt/rdf:Seq
    container (take xml:lang='x-default', else the first rdf:li). Returns a string or None."""
    if not xmp:
        return None
    try:
        root = ET.fromstring(xmp)
    except ET.ParseError:
        return None
    el = next((e for e in root.iter(f"{_DC}source")), None)
    if el is None:
        return None
    lis = list(el.iter(f"{_RDF}li"))
    if lis:
        default = next((li for li in lis if li.get(f"{_XMLNS}lang") == "x-default"), None)
        chosen = default if default is not None else lis[0]
        return (chosen.text or "").strip() or None
    return (el.text or "").strip() or None

def _extract_source_url(path):
    """Return (source_url, origin) from a PDF. origin is 'xmp'|'annotation'|None.
    XMP dc:source wins; else the first http(s) /URI annotation in page-then-list order.
    NEVER raises (any pymupdf/parse error -> (None, None))."""
    try:
        import fitz
        with fitz.open(str(path)) as doc:
            xmp = doc.get_xml_metadata()
            dc = _http_url_or_none(_dc_source_from_xmp(xmp))
            if dc:
                return dc, "xmp"
            for page in doc:
                for link in page.get_links():
                    uri = _http_url_or_none(link.get("uri"))
                    if uri:
                        return uri, "annotation"
    except Exception:
        return None, None
    return None, None


def _parse_page_anchors(text):
    """Build the captured-page set from per-page `(pN)` anchors, binding each anchor to
    the content that FOLLOWS it. A page counts as captured only if the segment between
    its anchor and the next anchor (or end of body) carries >= ANCHOR_MIN_WORDS real
    words. Range anchors `(pN-M)` are IGNORED on purpose: paste-pdf emits only per-page
    `(pN)` anchors (one per real page of content), so a `(p1-41)` one-liner must not be
    able to claim 41 pages of coverage it never pasted. Fenced code blocks are blanked
    first so a single pasted page that lists fabricated `(pNN)` tokens inside a ``` fence
    cannot forge coverage for pages it never pasted."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)   # drop fenced code blocks
    matches = list(re.finditer(r"\(p(\d+)\)", text))
    captured = set()
    for i, m in enumerate(matches):
        pg = int(m.group(1))
        seg_start = m.end()
        seg_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        segment = text[seg_start:seg_end]
        # strip any stray anchors inside the segment before counting real words
        words = len(re.sub(r"\(p\d+\)", " ", segment).split())
        if words >= ANCHOR_MIN_WORDS:
            captured.add(pg)
    return captured


def _largest_anchorless_run(captured, total_pages):
    """Length and start of the longest run of consecutive claimed pages (1..total_pages)
    that carry zero anchors. This catches a contiguous page drop (seen in practice: pp
    1-20 silently missing) that a global word-count cannot see."""
    largest = 0
    largest_start = None
    run = 0
    run_start = None
    for pg in range(1, total_pages + 1):
        if pg not in captured:
            if run == 0:
                run_start = pg
            run += 1
            if run > largest:
                largest, largest_start = run, run_start
        else:
            run = 0
    return largest, largest_start


def _parity_body_words(text):
    """Word count of the parity body (frontmatter block stripped, (pN) anchors removed)
    for the A.4 floor. Anchors are stripped so the count is apples-to-apples with the
    sidecar baseline (the tool's total_words, which excludes anchors); otherwise the
    page_count anchor tokens + any chart-patch additions inflate the body above baseline
    and a truncated paste could clear the floor on injected text alone. The frontmatter
    strip tolerates \\r\\n and only fires when the file actually opens with a `---` fence."""
    if re.match(r"^---[ \t]*\r?\n", text):
        body = re.sub(r"\A---[ \t]*\r?\n.*?\r?\n---[ \t]*\r?\n", "", text,
                      count=1, flags=re.DOTALL)
    else:
        body = text
    body = re.sub(r"\(p\d+\)", " ", body)   # drop anchors before counting
    return len(body.split())


def _content_words(text):
    """Word count with two known INFLATORS removed, so A.6 compares like with like.

    Found 2026-07-29 while auditing a 41-page report, whose parity copy read as 62.8% of raw
    and was actually COMPLETE (117.9% against an adjusted baseline):
    1. **Letter-spaced display type.** Design-heavy PDFs set headings as "I M P ROV I N G", which
       `get_text` returns as one token per LETTER — 2,508 single-char tokens in that 41-page report.
       A parity copy transcribes the heading as words, so raw always "wins" on a spaced heading.
    2. **Per-page boilerplate.** A running header/footer repeats once per page (43 copyright lines,
       40 running headers in that report). A parity copy correctly does NOT repeat page furniture 41 times.
    Counting either as missing CONTENT makes the gate fire on faithful copies — a false positive that
    would push an operator to pad a parity file with boilerplate to satisfy a number. Strip both."""
    toks = [t for t in text.split() if len(t) > 1]        # drop letter-spacing artifacts
    return len(toks)


def _parity_body_words(parity_text):
    """Word count of a parity copy's BODY: frontmatter and (pNN) anchors excluded. Shared by
    A.4 and A.6 so the two gates measure the same thing and can only disagree on the BASELINE."""
    body = parity_text
    if body.startswith("---"):
        end = body.find("\n---", 3)
        if end != -1:
            body = body[end + 4:]
    body = re.sub(r"\(p\d+(?:-\d+)?\)", " ", body)
    return _content_words(body)


def cmd_clean_review(args):
    """A.6 CLEAN REVIEW — independent-baseline coverage audit.

    The point: A.4 measures the parity body against the paste-pdf SIDECAR, which the same
    (possibly broken) paste wrote. That is a cached, derived baseline auditing its own producer —
    when the paste loses 77% of a document, the sidecar records the loss as the target and A.4
    passes. A.6 goes back to the ORIGINAL and re-derives the count through a DIFFERENT code path
    (pymupdf get_text, not pymupdf4llm.to_markdown), so the baseline cannot inherit the paste's
    blind spot.

    Run this on EVERY re_mined PDF ingest, and on any already-ingested source being audited.
    Exit 0 = parity body >= CLEAN_REVIEW_MIN_PCT of the independent count. Exit 1 = short (a real
    coverage gap; JSON names the shortfall). Exit 2 = usage/missing file."""
    original = Path(args.original)
    parity = Path(args.parity)
    if not original.is_file():
        _emit({"error": f"original not found: {original}"}, 2)
    if not parity.is_file():
        _emit({"error": f"parity copy not found: {parity}"}, 2)
    if original.suffix.lower() != ".pdf":
        _emit({"error": "clean-review is PDF-only (needs an independent text-layer read); "
                        "a web source's independent baseline is a re-capture, not this command"}, 2)

    try:
        import pymupdf
    except ImportError as e:
        _emit({"error": f"pymupdf not installed: {e}"}, 2)
        return                                                              # _emit exits
    try:
        with pymupdf.open(str(original)) as doc:
            raw_pages = [doc[i].get_text("text") for i in range(doc.page_count)]
    except Exception as e:
        _emit({"error": f"could not open/parse PDF: {e}"}, 2)
        return                                                              # _emit exits

    per_page = [_content_words(t) for t in raw_pages]
    # Drop per-page boilerplate: any line appearing on >= half the pages is a running
    # header/footer, which a faithful parity copy does NOT repeat per page. Counting it as
    # missing content is a false positive (see _content_words).
    line_pages = {}
    for t in raw_pages:
        for ln in {l.strip() for l in t.splitlines() if len(l.strip()) > 3}:
            line_pages[ln] = line_pages.get(ln, 0) + 1
    half = max(2, len(raw_pages) // 2)
    boiler = {ln for ln, n in line_pages.items() if n >= half}
    boiler_words = sum(_content_words(ln) * line_pages[ln] for ln in boiler)
    independent_words = max(1, sum(per_page) - boiler_words)
    parity_words = _parity_body_words(parity.read_text(encoding="utf-8", errors="replace"))
    pct = parity_words / independent_words if independent_words else 1.0

    # Cross-check against the sidecar when one exists: a LARGE gap between the sidecar baseline
    # and the independent count is the paste-failure fingerprint itself, and worth naming even
    # when the parity body happens to clear the floor.
    sidecar_words = None
    sidecar = args.sidecar and Path(args.sidecar) or parity.with_suffix(".paste.json")
    if sidecar.is_file():
        try:
            sidecar_words = json.loads(sidecar.read_text(encoding="utf-8")).get("total_words")
        except Exception:
            sidecar_words = None

    payload = {
        "original": str(original),
        "parity": str(parity),
        "independent_words": independent_words,
        "parity_body_words": parity_words,
        "pct_of_independent": round(pct, 4),
        "threshold": CLEAN_REVIEW_MIN_PCT,
        "page_count": len(per_page),
        "baseline_source": "pymupdf get_text (independent of paste-pdf), minus letter-spacing "
                           "artifacts and per-page boilerplate",
        "boilerplate_words_excluded": boiler_words,
        "boilerplate_lines": sorted(boiler)[:6],
    }
    if sidecar_words:
        payload["sidecar_words"] = sidecar_words
        payload["sidecar_vs_independent"] = round(sidecar_words / independent_words, 4) \
            if independent_words else None
        if sidecar_words < 0.85 * independent_words:
            payload["paste_failure_fingerprint"] = (
                f"the paste-pdf sidecar baseline ({sidecar_words} words) is far below the "
                f"independent read ({independent_words}); the PASTE under-extracted, so A.4 was "
                f"measuring against a broken target. Re-run paste-pdf (PASS 3 rescue) and rebuild "
                f"the parity body before trusting this source.")

    if pct < CLEAN_REVIEW_MIN_PCT:
        payload["clean_review_pass"] = False
        payload["reason"] = (
            f"parity body has {parity_words} words vs {independent_words} in an independent read "
            f"of the original ({pct:.1%} < {CLEAN_REVIEW_MIN_PCT:.0%}); "
            f"{independent_words - parity_words} words are unaccounted for")
        _emit(payload, 1)
        return                                                              # _emit exits
    payload["clean_review_pass"] = True
    _emit(payload, 0)


def cmd_reconcile(args):
    original = Path(args.original)
    parity = Path(args.parity)
    if not parity.is_file():
        _emit({"error": f"parity copy not found: {parity}"}, 2)
    parity_text = parity.read_text(encoding="utf-8", errors="replace")

    original_units = {}
    mismatch_reasons = []
    is_pdf = original.suffix.lower() == ".pdf"
    # A .pdf original is a local artifact the PDF path must read; a missing one is exit 2 with
    # JSON (the parity guard's contract), never an unhandled traceback. Web originals (the else
    # branch) are URLs/placeholders with no local file, so this guard is PDF-only.
    if is_pdf and not original.is_file():
        _emit({"error": f"PDF original not found: {original}"}, 2)

    if is_pdf:
        # PDF gets the two complementary coverage checks (A.1 contiguous-gap + A.4
        # paste-landed). A.1 catches a contiguous page drop that looks proportionally
        # full; A.4 catches a global truncation. Neither subsumes the other.
        # Load the paste-pdf sidecar ONCE: it carries both the machine-written page_count
        # (reused for A.1, avoids re-opening the PDF) and total_words (the A.4 baseline).
        sidecar = args.sidecar and Path(args.sidecar)
        if not sidecar:
            sidecar = parity.with_suffix(".paste.json")
        sidecar_data = {}
        if sidecar.is_file():
            sidecar_data = json.loads(sidecar.read_text(encoding="utf-8"))

        # A.1 contiguous-gap. Prefer the sidecar's page_count (machine-written by paste-pdf);
        # fall back to re-opening the PDF only when the sidecar lacks it (older sidecar / no
        # sidecar). A None count still fails A.1 closed below.
        total_pages = sidecar_data.get("page_count")
        if total_pages is None:
            total_pages = _count_pdf_pages(original)
        original_units["pages"] = total_pages
        captured = _parse_page_anchors(parity_text)
        largest_gap, gap_start = _largest_anchorless_run(captured, total_pages or 0)
        if not total_pages:
            # undeterminable page count must FAIL CLOSED — coverage cannot be verified
            mismatch_reasons.append(
                "A.1 contiguous-gap: PDF page count undeterminable; "
                "cannot verify coverage (failing closed)")
        elif largest_gap >= COVERAGE_MIN_GAP_RUN:
            end = gap_start + largest_gap - 1
            mismatch_reasons.append(
                f"A.1 contiguous-gap: pages {gap_start}-{end} "
                f"({largest_gap} consecutive) have no (pNN) anchor")

        # A.4 paste-landed: the baseline is the machine-written sidecar total_words, NOT
        # a model-authored frontmatter number — a truncated paste cannot forge a lower
        # baseline if it came from the tool.
        body_words = _parity_body_words(parity_text)
        paste_landed_pct = None
        if sidecar.is_file():
            baseline = sidecar_data.get("total_words")
            if baseline is None or baseline <= 0:
                # a present-but-zero/null baseline must FAIL CLOSED, not skip the check
                mismatch_reasons.append(
                    f"A.4 paste-landed: sidecar at {sidecar} has no usable total_words "
                    f"baseline (got {baseline!r}); re-run paste-pdf with --sidecar")
            else:
                paste_landed_pct = round(body_words / baseline, 4)
                if paste_landed_pct < PASTE_LANDED_PCT:
                    mismatch_reasons.append(
                        f"A.4 paste-landed: parity body {body_words} words is "
                        f"{paste_landed_pct:.0%} of the {baseline}-word paste baseline "
                        f"(floor {PASTE_LANDED_PCT:.0%}); paste was truncated or not pasted. "
                        f"Usual cause: a de-reflowed reading copy was pasted instead of the raw "
                        f"verbatim paste-pdf floor — paste the verbatim floor, do not clean it up")
        else:
            mismatch_reasons.append(
                f"A.4 paste-landed: no paste sidecar at {sidecar}; "
                f"run paste-pdf with --sidecar so the baseline cannot be forged")

        coverage = {
            "applicable": True,
            "captured_pages": sorted(captured),
            "missing_pages": sorted(set(range(1, (total_pages or 0) + 1)) - captured),
            "largest_gap": largest_gap,
            "paste_landed_pct": paste_landed_pct,
            "pass": not mismatch_reasons,
        }
    else:
        # WEB source WITH a parity body (the re_mined web path): the A.4 paste-landed floor, with
        # capture.py's rendered word_count as the baseline instead of a paste-pdf sidecar. There
        # are no page anchors, so A.1 (contiguous-gap) does not apply — A.4 is the web completeness
        # check. This closes the blind spot 9 of 12 workers flagged: a re_mined web source with a
        # parity copy used to hit "coverage not applicable" (a silent pass on a truncated paste).
        # single_draw (no-parity) web sources never reach reconcile (pipeline-core LIGHTWEIGHT
        # PATH), so this is not a claim that every web source must run A.4. The baseline is the
        # TOOL's count (capture.py), never a model-authored number, so a truncated paste cannot
        # forge a lower baseline. NOTE: when called without a baseline this fails closed; that is
        # correct for a re_mined source (coverage must be verifiable), and such a source is exactly
        # the one the controller invokes reconcile on.
        baseline = args.web_baseline_words
        body_words = _parity_body_words(parity_text)
        paste_landed_pct = None
        if baseline is None:
            # No baseline supplied for a web original -> cannot verify coverage -> FAIL CLOSED.
            mismatch_reasons.append(
                "A.4 paste-landed (web): no --web-baseline-words supplied; pass capture.py's "
                "rendered word_count so coverage can be verified (failing closed)")
        elif baseline <= 0:
            mismatch_reasons.append(
                f"A.4 paste-landed (web): baseline word count is {baseline} (not usable); "
                f"re-run capture.py and pass its word_count")
        else:
            paste_landed_pct = round(body_words / baseline, 4)
            if paste_landed_pct < PASTE_LANDED_PCT:
                mismatch_reasons.append(
                    f"A.4 paste-landed (web): parity body {body_words} words is "
                    f"{paste_landed_pct:.0%} of the {baseline}-word capture baseline "
                    f"(floor {PASTE_LANDED_PCT:.0%}); the web paste was truncated or not fully "
                    f"reproduced. Paste the WHOLE captured body, every section.")
        coverage = {
            "applicable": True,
            "kind": "web",
            "baseline_words": baseline,
            "body_words": body_words,
            "paste_landed_pct": paste_landed_pct,
            "pass": not mismatch_reasons,
        }
        original_units["note"] = "web source; A.4 paste-landed against capture word_count (no A.1)"

    payload = {
        "original": str(original),
        "parity": str(parity),
        "original_units": original_units,
        "coverage": coverage,
        "mismatch_reasons": mismatch_reasons,
        "pass": not mismatch_reasons,
    }
    _emit(payload, 0 if not mismatch_reasons else 1)


# --- tokens (R7 budget gate) ---------------------------------------------------

def _extract_pdf_text(path):
    """Best-effort PDF text extraction for the token estimate. Tries pypdf, then the
    `pdftotext` CLI if present. Returns None if neither yields text (e.g. a scan with
    no text layer), so the caller can flag rather than estimate off raw bytes."""
    try:
        from pypdf import PdfReader
        pages = PdfReader(str(path)).pages
        text = "\n".join((pg.extract_text() or "") for pg in pages)
        if text.strip():
            return text
    except Exception:
        pass
    try:
        import subprocess
        out = subprocess.run(
            ["pdftotext", str(path), "-"],
            capture_output=True, text=True, timeout=120,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout
    except Exception:
        pass
    return None


def _gate_verdict(estimate):
    """Return (over_budget_value, exit_code) for the R7 gate.
    estimate is None for an unestimable source (image-only PDF)."""
    if estimate is None:
        return "unknown", 1        # cannot verify budget -> fail closed
    if estimate > R7_TOKEN_FLOOR:
        return "soft", 1
    return False, 0


def cmd_tokens(args):
    path = Path(args.path)
    if not path.is_file():
        _emit({"error": f"not a file: {path}"}, 2)   # usage error precedes the gate
    # A binary PDF read as text gives garbage-large estimates (read_text decodes raw
    # bytes). Extract the text layer first; if that fails (image-only scan), say so
    # rather than estimating off the binary, which would falsely trip the budget gate.
    if path.suffix.lower() == ".pdf":
        text = _extract_pdf_text(path)
        if text is None:
            payload = {
                "path": str(path),
                "chars": None,
                "words": None,
                "token_estimate": None,
                "method": "pdf has no extractable text layer (image-only scan?); "
                          "token estimate unavailable, judge budget from page count + visual read",
            }
            if args.gate:
                over, code = _gate_verdict(None)   # "unknown", 1
                payload["over_budget"] = over
                _emit(payload, code)
            _emit(payload)
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
    chars = len(text)
    words = len(text.split())
    est_from_chars = chars / CHARS_PER_TOKEN
    est_from_words = words * TOKENS_PER_WORD
    # conservative: take the larger estimate so the budget gate errs toward stopping
    estimate = int(round(max(est_from_chars, est_from_words)))
    payload = {
        "path": str(path),
        "chars": chars,
        "words": words,
        "token_estimate": estimate,
        "method": "char/word heuristic (max of /4 and *1.3); live count_tokens preferred when available",
    }
    if args.gate:
        over, code = _gate_verdict(estimate)
        payload["over_budget"] = over
        _emit(payload, code)
    _emit(payload)


# --- pubdate (T9/T11 publication-date fallback rung 2: PDF /CreationDate) -------

# PDF date string per ISO 32000-1: D:YYYYMMDDHHmmSSOHH'mm' where everything after the
# year is optional, the D: prefix is sometimes absent, and the timezone apostrophes are
# sometimes missing (e.g. +0300). dateutil CANNOT parse this; hand-roll it.
_PDF_DATE_RE = re.compile(
    r"^D?:?"
    r"(?P<year>\d{4})"
    r"(?P<month>\d{2})?"
    r"(?P<day>\d{2})?"
    r"(?P<hour>\d{2})?"
    r"(?P<minute>\d{2})?"
    r"(?P<second>\d{2})?"
    r"(?P<tz>Z|[+-]\d{2}'?\d{2}'?)?"
    r"$"   # anchor the END: 'D:2023xyz' must NOT match as a valid year (trailing junk = unparseable)
)


def _parse_pdf_date(date_str):
    """Parse a PDF D: date to a timezone-aware datetime, or None on ANY failure.
    pymupdf returns '' (empty string), not None, for a missing field, so an
    empty/whitespace input must short-circuit to None (not raise). A regex that
    matches but yields an impossible date (e.g. D:20230231) raises ValueError in the
    datetime() constructor; that is caught and returns None so the rung demotes."""
    if not date_str or not date_str.strip():
        return None
    m = _PDF_DATE_RE.match(date_str.strip())
    if not m:
        return None
    parts = m.groupdict()
    try:
        year = int(parts["year"])
        month = int(parts["month"] or 1)
        day = int(parts["day"] or 1)
        hour = int(parts["hour"] or 0)
        minute = int(parts["minute"] or 0)
        second = int(parts["second"] or 0)
        tz = _parse_pdf_tz(parts["tz"])
        if tz is None:  # malformed offset present -> demote, never build a naive datetime
            return None
        return datetime(year, month, day, hour, minute, second, tzinfo=tz)
    except (ValueError, TypeError):
        return None


def _pdf_date_precision(date_str):
    """True precision of a PDF D: date string: 'day' | 'month' | 'year', or None when
    unparseable. A year-only (D:2026) or month-only (D:202605) PDF date must NOT be
    reported as day-precise downstream — the fallback chain ranks precision, so a
    fabricated day would let a coarse PDF date outrank a coarser-but-honest source."""
    if not date_str or not date_str.strip():
        return None
    # Must agree with _parse_pdf_date: a string that DOES NOT parse to a real datetime
    # has no precision. Otherwise an impossible date (D:20231345) would report 'day'
    # while _parse_pdf_date returns None -> a fabricated day-precision rank.
    if _parse_pdf_date(date_str) is None:
        return None
    parts = _PDF_DATE_RE.match(date_str.strip()).groupdict()
    if parts["day"]:
        return "day"
    if parts["month"]:
        return "month"
    return "year"


def _parse_pdf_tz(tz):
    """PDF tz: 'Z', "+HH'mm'", '-HHmm', or absent. Absent/Z -> UTC. Returns a tzinfo,
    or None for an out-of-range offset so the caller demotes the whole date rather than
    accepting a wrong-but-plausible datetime built from a garbled offset."""
    if not tz or tz == "Z":
        return timezone.utc
    sign = 1 if tz[0] == "+" else -1
    digits = re.sub(r"\D", "", tz)  # strip the apostrophes, keep HHmm
    hh = int(digits[0:2] or 0)
    mm = int(digits[2:4] or 0)
    if not (0 <= hh < 24 and 0 <= mm < 60):
        return None
    return timezone(sign * timedelta(hours=hh, minutes=mm))


def _pubdate_bounds_ok(dt):
    """T11 hard gate. dt is tz-aware. Reject a future date (> today + slack) or one
    older than the PDF-spec era. Compared in UTC to avoid naive-datetime bugs."""
    dt_utc = dt.astimezone(timezone.utc)
    if dt_utc.year < PUBDATE_MIN_YEAR:
        return False
    today_utc = datetime.now(timezone.utc)
    if dt_utc > today_utc + timedelta(days=PUBDATE_FUTURE_SLACK_DAYS):
        return False
    return True


def cmd_pubdate(args):
    """Read a PDF's /CreationDate (publication-date fallback rung 2). Returns JSON with
    the parsed ISO date + a bounds verdict; ALWAYS exit 0 with JSON (or exit 2 for a
    missing path / non-pdf), NEVER a raw pymupdf traceback the skill would misread.
    The model supplies the rung-1 'stated' date from prose; this is only rung 2."""
    path = Path(args.path)
    if not path.is_file():
        _emit({"error": f"not a file: {path}"}, 2)
    if path.suffix.lower() != ".pdf":
        _emit({"error": f"pubdate reads PDF metadata only; not a pdf: {path}"}, 2)
    try:
        import fitz  # pymupdf; venv-only (Python 3.12). Wrap so any import/read
        # error returns a clean None-result instead of crashing the skill.
        with fitz.open(str(path)) as doc:
            meta = doc.metadata or {}
        creation_raw = meta.get("creationDate") or ""
        mod_raw = meta.get("modDate") or ""
    except Exception as e:  # corrupt PDF, missing lib, etc. -> demote cleanly
        _emit({
            "path": str(path),
            "pdf_creation_date": None,
            "pdf_mod_date": None,
            "bounds_ok": False,
            "error": f"pymupdf metadata read failed: {e}",
        })
    creation_dt = _parse_pdf_date(creation_raw)
    mod_dt = _parse_pdf_date(mod_raw)
    bounds_ok = creation_dt is not None and _pubdate_bounds_ok(creation_dt)
    _emit({
        "path": str(path),
        "pdf_creation_date": creation_dt.date().isoformat() if creation_dt else None,
        "pdf_creation_date_precision": _pdf_date_precision(creation_raw) if creation_dt else None,
        "pdf_mod_date": mod_dt.date().isoformat() if mod_dt else None,
        "pdf_creation_date_raw": creation_raw or None,
        "bounds_ok": bounds_ok,   # T11: only a bounds_ok creation date may be stamped 'pdf_metadata'
    })


def cmd_source_url(args):
    """Extract the upstream source URL from a PDF (XMP dc:source / first http(s) /URI annot).
    With --ping, classify reachability (live|gated|dead) via a hardened no-redirect, private-
    host-blocked probe. ALWAYS exit 0 when the file parses (null url is a valid answer); exit 2
    for a missing path / non-pdf. NEVER blocks ingest; reachability is advisory metadata."""
    path = Path(args.path)
    if not path.is_file():
        _emit({"error": f"not a file: {path}"}, 2)
    if path.suffix.lower() != ".pdf":
        _emit({"error": f"source-url reads PDF metadata only; not a pdf: {path}"}, 2)
    url, origin = _extract_source_url(path)
    reachability = "unchecked"
    if args.ping and url:
        reachability = _classify_reachability(url)
    _emit({
        "source_url": url,
        "source_url_origin": origin,
        "reachability": reachability,
    })


# --- paste-pdf (R1 mechanical text floor, native-first two-pass) ---------------

def _reflow_suspect(page_count, words_per_page):
    """5A: True when the PDF is a print-to-PDF of a scrolling page — 1-2 logical pages with a
    huge words-per-page. Such a doc has no real page structure; a de-reflowed 'reading copy'
    paste will fail A.4, so the worker must paste the raw verbatim floor. Advisory only."""
    if page_count > REFLOW_SUSPECT_MAX_PAGES:
        return False
    return bool(words_per_page) and max(words_per_page) >= REFLOW_SUSPECT_WORDS_PER_PAGE


def _preview_pdf_signal(body, total_words):
    """5B: True when the body carries publisher access-wall markers AND is short — the tell of a
    'section snippets' preview masquerading as full text (results absent). Markers alone do not
    flag (a long doc may merely mention 'purchase PDF'); markers + short body is the signal."""
    if total_words >= PREVIEW_PDF_MAX_WORDS:
        return False
    low = body.lower()
    return any(marker in low for marker in PREVIEW_PDF_MARKERS)


_PICTURE_PLACEHOLDER_RE = re.compile(
    r"\*\*==> picture \[[^\]]*\] intentionally omitted <==\*\*")


def _md_content_words(md_text):
    """Word count of a to_markdown page EXCLUDING its own picture placeholders.

    Critical for the rescue ratio: `**==> picture [462 x 15] intentionally omitted <==**` is
    SIX words of tooling noise per placeholder, and a page that is nothing BUT placeholders can
    therefore post a healthy-looking word count. Observed 2026-07-29 on one page — 31 placeholders
    produced 243 "words" against 340 real raw words, a 0.71 ratio that sailed over the 0.60 rescue
    cut while the page contained ZERO extracted text. Counting tooling noise as content is how a
    fully-empty page passes a coverage check."""
    return len(_PICTURE_PLACEHOLDER_RE.sub(" ", md_text).split())


def _needs_native_rescue(md_words, raw_words):
    """PASS 3: True when to_markdown under-extracted a page that HAS a native text layer, so the
    raw get_text('text') should be swapped in. This is the 'text spans mis-classified as pictures'
    case (a 28-page report: 25/28 pages emitted 'picture intentionally omitted' instead of their words).

    NOT an OCR decision — OCR made that document strictly worse. Pages with too little raw text to
    judge are left alone, so a legitimately sparse page (title card, section divider) never trips
    this, and a healthy page (ratio ~1.0) is untouched."""
    if raw_words < PASTE_RESCUE_MIN_RAW_WORDS:
        return False
    return md_words < PASTE_RESCUE_RATIO * raw_words


def cmd_paste_pdf(args):
    """Native-first PDF → (pNN)-anchored markdown paste. Pass 1 native (highest
    fidelity); Pass 2 OCRs ONLY pages that came back empty. Runs under the plugin venv
    on Python >=3.10. The model pastes the `paste` body verbatim; it does no reading."""
    try:
        import pymupdf.layout   # REQUIRED before pymupdf4llm to enable OCR (issue #4833)
        import pymupdf4llm
    except ImportError as e:
        _emit({"error": f"pymupdf4llm/pymupdf.layout not installed: {e}"}, 2)
        return                                                              # _emit exits

    if not Path(args.path).is_file():
        _emit({"error": f"not a file: {args.path}"}, 2)
        return                                                              # _emit exits

    # PASS 1 — NATIVE (use_ocr=False). Highest fidelity, fastest, fewest tokens. Bench
    # (2026-05-29) on the real corpus: native beat OCR on words AND tokens AND time on all
    # three decks. The largest: native 5,490 words / ~7,955 tok / 8s vs OCR 4,362 / ~5,936 / 140s.
    # Blanket OCR re-rasterizes text-native pages and LOSES content — never default to it.
    try:
        with _stdout_to_stderr():
            chunks = pymupdf4llm.to_markdown(args.path, page_chunks=True, use_ocr=False)
    except Exception as e:  # corrupt/unopenable PDF: clean error, not a raw traceback
        _emit({"error": f"could not open/parse PDF: {e}"}, 2)
        return                                                              # _emit exits
    pages = [c["text"] for c in chunks]
    words_per_page = [len(p.split()) for p in pages]   # rough; counts md table pipes too

    # PASS 2 — OCR FALLBACK on ONLY the pages that came back empty (image-only/scanned).
    # Text-native pages are never OCR'd. This closes the image-only hole without degrading
    # normal PDFs. ocr_pages are flagged low_confidence (OCR can garble).
    ocr_pages = [i for i, w in enumerate(words_per_page) if w == 0]   # 0-based
    if ocr_pages:
        try:
            with _stdout_to_stderr():
                ocr_chunks = pymupdf4llm.to_markdown(args.path, pages=ocr_pages,
                                                     page_chunks=True, use_ocr=True)
            # Assign by each chunk's own 1-based page_number, NOT by zip position:
            # to_markdown may drop or reorder chunks, and a positional zip would silently
            # write one page's OCR text into another page's slot. A chunk missing the
            # page_number key raises here and is caught (clean error 2, not a raw
            # traceback that the SKILL would misread as route-to-R10).
            for oc in ocr_chunks:
                idx = oc["metadata"]["page_number"] - 1   # page_number is 1-based
                pages[idx] = oc["text"]
                words_per_page[idx] = len(oc["text"].split())
        except Exception as e:  # OCR failure / unexpected chunk schema: clean error 2
            _emit({"error": f"OCR fallback failed: {e}"}, 2)
            return                                                          # _emit exits

    # PASS 3 — NATIVE-TEXT RESCUE on pages to_markdown under-extracted. This is NOT an OCR
    # pass: the text layer is present and native, to_markdown just mis-classified the spans as
    # pictures. Compare each page's md word count against pymupdf's own get_text("text") and
    # swap in the raw text wherever md returned <PASTE_RESCUE_RATIO of it. Text-native pages
    # that extracted correctly are untouched (ratio ~1.0), so this cannot degrade a normal PDF.
    # rescued_pages are flagged low_confidence by the SKILL: the rescued body is raw text, so it
    # loses to_markdown's table/heading markup and needs a human eye on structure.
    rescued_pages = []
    near_miss_pages = []
    md_words_before = list(words_per_page)
    try:
        import pymupdf
        with pymupdf.open(args.path) as _doc:
            raw_pages = [_doc[i].get_text("text") for i in range(_doc.page_count)]
    except Exception:
        raw_pages = []          # rescue is best-effort; never fail the paste over it
    if len(raw_pages) == len(pages):
        for i, raw in enumerate(raw_pages):
            raw_w = len(raw.split())
            # Judge on CONTENT words, excluding to_markdown's own picture placeholders: a page
            # that is nothing but placeholders would otherwise post a healthy ratio.
            md_content = _md_content_words(pages[i])
            md_words_before[i] = md_content
            if _needs_native_rescue(md_content, raw_w):
                pages[i] = raw
                words_per_page[i] = raw_w
                rescued_pages.append(i + 1)                          # 1-based
            elif raw_w >= PASTE_RESCUE_MIN_RAW_WORDS and \
                    md_words_before[i] < PASTE_RESCUE_NEAR_MISS * raw_w:
                # Above the rescue cut but still visibly lossy: surface, never auto-swap.
                near_miss_pages.append({"page": i + 1, "md_words": md_words_before[i],
                                        "raw_words": raw_w,
                                        "ratio": round(md_words_before[i] / raw_w, 2)})

    total_words = sum(words_per_page)
    if total_words < PASTE_EMPTY_TOTAL_WORDS:
        _emit({"paste": None, "reason":
               "no text layer and OCR empty; route to R10"}, 1)            # → R10, exits
        return
    # pages still empty after the OCR fallback (genuinely blank/unreadable)
    empty_pages = [i + 1 for i, w in enumerate(words_per_page) if w == 0]
    body = "\n\n".join(f"(p{i+1})\n{txt.strip()}" for i, txt in enumerate(pages))
    payload = {
        "paste": body,
        "page_count": len(pages),
        "words_per_page": words_per_page,
        "total_words": total_words,
        "ocr_pages": [i + 1 for i in ocr_pages],   # 1-based; → low_confidence flag
        "empty_pages": empty_pages,
        # 1-based pages where PASS 3 swapped in pymupdf get_text("text") because to_markdown
        # under-extracted (text spans mis-classified as pictures). → low_confidence flag each:
        # the rescued text is faithful prose but carries no markdown table/heading structure.
        "rescued_pages": rescued_pages,
        # Pages ABOVE the rescue cut but below PASTE_RESCUE_NEAR_MISS: reported, never auto-swapped.
        # The 0.60 cut came from one document; this band is where that choice is load-bearing, so
        # the operator sees it. Spot-check these pages against the original before trusting them.
        "near_miss_pages": near_miss_pages,
    }
    if near_miss_pages:
        payload["near_miss_note"] = (
            f"{len(near_miss_pages)} page(s) extracted below {PASTE_RESCUE_NEAR_MISS:.0%} of their "
            f"raw text but above the {PASTE_RESCUE_RATIO:.0%} rescue cut, so they were NOT swapped. "
            f"Spot-check them against the original: if content is visibly missing, re-run with a "
            f"higher cut or hand-patch those pages. Pages: "
            f"{[p['page'] for p in near_miss_pages]}")
    if rescued_pages:
        payload["rescue_note"] = (
            f"{len(rescued_pages)} of {len(pages)} page(s) were rescued via pymupdf "
            f"get_text('text') because to_markdown emitted 'picture intentionally omitted' "
            f"for their text spans; rescued pages carry NO markdown table structure, so "
            f"verify any table on them against the original before relying on its layout")
    # Advisory signals (non-blocking; do NOT change the exit code) — surface a layout the worker
    # would otherwise discover the hard way. 5A: a reflow-suspect doc → paste the RAW floor, never
    # a de-reflowed copy (which fails A.4). 5B: a publisher preview → confirm the RESULTS are
    # present (grep β/t/p/tables) before treating it as a full-text parity surface; hunt the
    # preprint/green-OA full text if it is a snippets preview.
    if _reflow_suspect(len(pages), words_per_page):
        payload["reflow_suspect"] = True
        payload["reflow_suspect_reason"] = (
            f"{len(pages)} page(s) with up to {max(words_per_page)} words/page looks like a "
            f"print-to-PDF of a scrolling page; paste the RAW verbatim floor, do NOT de-reflow it")
    if _preview_pdf_signal(body, total_words):
        payload["preview_pdf_suspect"] = True
        payload["preview_pdf_reason"] = (
            f"access-wall markers present with only {total_words} words; likely a publisher "
            f"'section snippets' preview, not full text. Confirm the RESULTS are present before "
            f"treating it as a parity surface; otherwise hunt the preprint/green-OA full text")
    # A.4 baseline provenance: persist the machine-written total_words where reconcile
    # reads it, so a model that truncates the paste cannot also forge a lower baseline.
    if args.sidecar:
        try:
            Path(args.sidecar).write_text(json.dumps(payload, ensure_ascii=False),
                                          encoding="utf-8")
        except OSError as e:  # bad path must not route a good paste to R10
            payload["sidecar_write_error"] = str(e)
    _emit(payload, 0)


# --- snapshot-check (T3/T6 destructive-teardown gate) --------------------------

def cmd_snapshot_check(args):
    """T6 PRE-TEARDOWN GATE. The destructive re-extract teardown (T6 step 1,
    `UPDATE sources SET status='reingesting'`) MUST NOT run unless the T3 snapshot
    `sources/.<slug>.pre-reingest.md` is on disk AND non-empty. Without it the T7
    damage diff has no baseline and a teardown-then-crash is unrecoverable.

    Fail CLOSED: exit 1 (block) on a missing OR empty (whitespace-only) file, exit 0
    (proceed) only when the file exists with real content. This converts the prose
    ordering promise (snapshot-before-teardown) into a machine guard the SKILL branches
    on by exit code, same as every other gate here. Checked by `is None or empty`, never
    truthiness, so a 0-byte snapshot can never be mistaken for a valid baseline."""
    path = Path(args.path)
    if not path.is_file():
        _emit({"snapshot_path": str(path), "ok": False,
               "reason": "snapshot file MISSING; refusing teardown (T7 baseline unrecoverable)"}, 1)
    if not path.read_text(encoding="utf-8", errors="replace").strip():
        _emit({"snapshot_path": str(path), "ok": False,
               "reason": "snapshot file EMPTY; refusing teardown (T7 baseline unrecoverable)"}, 1)
    _emit({"snapshot_path": str(path), "ok": True,
           "reason": "snapshot present and non-empty; teardown may proceed"}, 0)


# Allowed-sets (fail-closed). Single source of truth for the scope axes. Add a client slug
# in $LORE_HOME/config.json and an audience HERE, never as a DB CHECK (mirrors status / freshness_contract).
def _load_client_scopes():
    """Confidential client slugs come from the user's corpus config, never from code.
    Order: $LORE_CLIENT_SCOPES (comma list) > $LORE_HOME/config.json "client_scopes"."""
    env = os.environ.get("LORE_CLIENT_SCOPES")
    if env is not None:
        return {s.strip() for s in env.split(",") if s.strip()}
    home = os.path.expanduser(os.environ.get("LORE_HOME", "~/lore"))
    cfg = os.path.join(home, "config.json")
    try:
        with open(cfg, encoding="utf-8") as f:
            return {str(s).strip() for s in json.load(f).get("client_scopes", []) if str(s).strip()}
    except FileNotFoundError:
        return set()


# 'industry-research' is the built-in public-by-default shared scope.
ALLOWED_CLIENT_SCOPES = {"industry-research"} | _load_client_scopes()  # NULL/empty = public
ALLOWED_AUDIENCES = {"research", "internal-ops",
                     "competitive-intel", "marketing"}  # NULL/empty = research (the default)
# capture_mode: the survey re-mine JUDGMENT that ROUTES the whole ingest path. Skill-enforced
# (no DB CHECK, zero-migration), so it needs the same fail-closed validator every other
# skill-enforced enum has. NULL/empty normalizes to re_mined: the 13 pre-migration rows are
# all heavy/parity, and the schema comment reads NULL as legacy heavy. A non-empty UNRECOGNIZED
# value (e.g. the 'single-draw' hyphen typo) fails closed instead of silently defaulting to the
# heavy path — silent defaulting is how a single_draw source would wrongly take the worker path.
ALLOWED_CAPTURE_MODES = {"single_draw", "re_mined"}  # NULL/empty = re_mined (legacy/default)


def cmd_validate_scope(args):
    """Validate a proposed client_scope + audience against the allowed-sets BEFORE any DB write.
    Fail CLOSED: exit 1 on an unrecognized non-empty value; exit 0 with the normalized values
    otherwise. Empty/absent client_scope normalizes to None (public); empty/absent audience
    normalizes to 'research' (the default). The SKILL branches on the exit code so an unknown
    scope can never reach the three-table write."""
    raw_scope = (args.client_scope or "").strip() or None
    raw_aud = (args.audience or "").strip() or None

    if raw_scope is not None and raw_scope not in ALLOWED_CLIENT_SCOPES:
        _emit({"client_scope": raw_scope, "audience": raw_aud, "ok": False,
               "reason": f"unrecognized client_scope {raw_scope!r}; "
                         f"allowed: None(public) | {sorted(ALLOWED_CLIENT_SCOPES)}"}, 1)

    audience = raw_aud if raw_aud is not None else "research"
    if audience not in ALLOWED_AUDIENCES:
        _emit({"client_scope": raw_scope, "audience": raw_aud, "ok": False,
               "reason": f"unrecognized audience {raw_aud!r}; "
                         f"allowed: {sorted(ALLOWED_AUDIENCES)} (None defaults to 'research')"}, 1)

    _emit({"client_scope": raw_scope, "audience": audience, "ok": True,
           "reason": "scope + audience valid"}, 0)


def cmd_validate_capture_mode(args):
    """Validate a proposed capture_mode against the allowed-set BEFORE it ROUTES the ingest path
    (single_draw = lightweight inline write; re_mined = heavy worker dispatch). Fail CLOSED: exit
    1 on an unrecognized non-empty value; exit 0 with the normalized value otherwise. Empty/absent
    normalizes to 're_mined' (the legacy/default — the 13 pre-migration rows are all heavy). The
    SURVEY branches on the exit code so a typo (e.g. 'single-draw') can never silently fall through
    to the heavy default and route a single_draw source to the worker."""
    raw = (args.capture_mode or "").strip() or None
    if raw is not None and raw not in ALLOWED_CAPTURE_MODES:
        _emit({"capture_mode": raw, "ok": False,
               "reason": f"unrecognized capture_mode {raw!r}; "
                         f"allowed: {sorted(ALLOWED_CAPTURE_MODES)} "
                         f"(None/empty defaults to 're_mined')"}, 1)
    mode = raw if raw is not None else "re_mined"
    _emit({"capture_mode": mode, "ok": True,
           "reason": "capture_mode valid"}, 0)


# --- frontmatter-check (parity completeness gate, step 4 -> step 6) -------------

# Fields every parity copy MUST carry, non-empty, before the three-table write. Kept in
# sync with shared/parity-template.md (a desync test asserts this set ⊆ the template). NOT
# hard-required (optional/conditional, must NOT trip the gate): authors, jurisdiction
# (legal-only), date_snapshot (point_in_time-only), genre/lifecycle_stage/platform/publisher
# (non-db reader fields), original_path (conditional below).
FRONTMATTER_REQUIRED = (
    "source_name", "source_url", "source_tier", "source_type", "domain", "confidence",
    "population", "geography", "comparison_basis", "date_of_data", "source_format",
    "freshness_contract", "date_published", "date_published_precision",
    "capture_reconciliation", "status", "ingested_at",
)

# Fields that MUST be deliberate but may legitimately have no value, satisfied by an explicit
# sentinel instead of a real value. `date_of_data` (when the underlying data was COLLECTED) is
# often genuinely absent: a qualitative vendor blog, an undated explainer, a page that states a
# publish date but no collection window. It is DISTINCT from date_published (which has its own
# precision rungs incl. ingestion_fallback). The field stays REQUIRED-PRESENT (a silent blank
# still fails closed), but an explicit "n/a" / "not-found" / "unknown" counts as present: the
# absence is recorded as a deliberate choice, never a forced filler that corrupts the column.
# Same spirit as date_published_precision='ingestion_fallback' — honest "not found" is a value.
DATE_OF_DATA_SENTINELS = ("n/a", "not-found", "not found", "unknown", "none", "undisclosed", "not-disclosed")

# `source_url` is normally required (every source carries its address), but a genuinely local-only
# document — an internal client PDF, a deck that has no upstream URL — has no address to record.
# pipeline-core step 1 explicitly permits source_url NULL for that case. The gate must not
# fail-closed on a state the pipeline allows, but it must NOT become a blanket opt-out either: a
# none-marker counts ONLY when `original_path` is present (i.e. the doc genuinely lives as a local
# artifact). A web source claiming "none" with no local file has no home for the source and still
# fails. A silent blank always fails (must be a deliberate declaration). Same spirit as the
# date_of_data sentinel: honest "no URL exists" is a value, never a corrupting filler.
SOURCE_URL_NONE_SENTINELS = ("none", "n/a", "not-applicable", "not applicable", "no-url", "no url")

# `capture_reconciliation` was REQUIRED-PRESENT but its CONTENT was never validated: the
# required-field loop only asserts the string is non-empty, so "pages: 28, tables: 12" and
# "pages: 999, tables: banana" passed identically. Corpus audit 2026-07-29 (26 ingested PDF
# sources with parity copies + originals): page counts 26/26 CORRECT, table counts 11/26 wrong
# by >2x, wrong since the first source. That split IS the diagnosis -- every machine-derived field was
# right; the one eyeballed, ungated field was wrong for months across multiple operators. Same
# failure SHAPE as the PASS-3 bug (guard keyed on ZERO, not less-than-expected) and the A.4 hole
# (a baseline that cannot audit the extraction that produced it): the gate answered a cheaper
# question than the one that mattered and returned green.
#
# SCOPE CORRECTION, same day: the first version of this fix ALSO gated `pages` against the PDF
# and told operators to always pass --original. That was redundant machinery. Measured after the
# fact: reconcile A.1 already derives page coverage from the `(pNN)` anchors, independently
# accounts for every page on 24 of 26 corpus PDFs, and catches a simulated 14-of-28-page
# truncation on its own with no tally involved. So the tally's `pages` component protects nothing
# A.1 does not already protect, better. --original is now OPTIONAL and is a convenience
# spot-check, NOT a fidelity gate. Recorded because the reflex to add a checker is right in shape
# and was wrong here: measure whether an existing gate already owns the question first.
#
# What this field IS: a human-readable note for a reader of the parity copy. Nothing downstream
# reads it (0 references in the check skill); no citable claim has ever rested on it. Fidelity is
# owned by A.1 (page anchors), A.4 (paste-landed vs sidecar), and A.6 (independent baseline).
#
# What the gate below therefore does, and all it does: keep the field HONEST rather than
# authoritative.
#   * The value must be well-formed -- a countable number at the head of each component, so a
#     guess cannot hide behind prose.
#   * `sections`/`tables`/`figures` have NO trustworthy machine baseline. pymupdf `find_tables`
#     was MEASURED and REJECTED as a gate input: 167 tables on a 61-page slide deck (counting
#     chart gridlines), 1 on a 40-page academic paper. It over-counts decks and under-counts
#     papers, so gating on it would replace a wrong number with a differently-wrong number
#     wearing machine authority. Those components accept an explicit `not-counted` sentinel.
#     An honest "not counted" is a value; an invented number is corruption. Same pattern as
#     DATE_OF_DATA_SENTINELS and date_published_precision='ingestion_fallback'. THIS is the part
#     that addresses the root cause: operators estimated because the format demanded a number and
#     offered no way to say "I did not count this."
# `pages` may not be `not-counted` for a PDF (a PDF has a page count; say what it is); a web
# source has no pages, so `pages: n/a (web)` is correct there.
TALLY_NOT_COUNTED_SENTINELS = ("not-counted", "not counted", "uncounted", "n/a", "unknown")
TALLY_SOFT_KEYS = ("sections", "tables", "figures")


# Split on commas that are NOT inside brackets or parentheses. The corpus (measured, not
# assumed) annotates tallies heavily and those annotations contain commas:
#   "pages: 1 (web), sections: 6 (store nav: Campaign, Limited Time Offers), tables: 0"
# A naive raw.split(",") shreds those into nonsense segments and fails 37 of 78 legitimate
# parity copies. Strictness belongs on the NUMBER, never on the operator's prose.
_TALLY_SPLIT = re.compile(r",\s*(?=[A-Za-z_][A-Za-z_ -]*\s*:)")
# A value is read as: leading integer (or sentinel), then any free-form annotation. This is
# the deliberate contract -- `sections: 8 (H2)` and `figures: 0 (decorative UI art)` are
# HONEST records (a real count naming its basis), not defects. What the gate refuses is a
# value with no countable number at its head (pure prose) or a wrong `pages`.
_TALLY_VALUE = re.compile(r"^(\d+)\s*(.*)$", re.DOTALL)


def _parse_tally(raw, is_pdf=True):
    """Parse a `capture_reconciliation` string into ({key: int-or-None}, [problems], [sentinels]).

    Accepts `key: <int>`, `key: <int> <annotation>` (parenthetical or bracketed, commas and
    colons allowed inside), and `key: <not-counted sentinel>`. A value of None means "declared
    not-counted". A missing, non-numeric, or zero `pages` is a problem, never a silent pass.

    `is_pdf` gates the pages-sentinel rule. A PDF HAS a page count, so `pages` must be a real
    number there (a sentinel would re-open the hole this gate closes). A WEB source has no
    pages at all, so `pages: n/a (web)` is the HONEST answer and must be accepted -- measured
    against the corpus 2026-07-29, where 11 of 74 parity copies legitimately use it. Rejecting
    it was this gate's own version of the very mistake it exists to catch: a rule imposed from
    assumption instead of from the data."""
    parsed, problems, sentinels = {}, [], []
    raw = raw.strip()
    if not raw:
        return parsed, ["tally is empty"], sentinels
    # tolerate ';' as a segment separator (used by a few parity copies) alongside ','
    raw = re.sub(r";\s*(?=[A-Za-z_][A-Za-z_ -]*\s*:)", ", ", raw)
    segs = [s.strip() for s in _TALLY_SPLIT.split(raw) if s.strip()]
    for seg in segs:
        if ":" not in seg:
            problems.append(f"tally segment is not `key: value`: {seg!r}")
            continue
        key, _, val = seg.partition(":")
        key = key.strip().lower()
        val = val.strip()
        # A sentinel may itself carry an annotation, e.g. "not-counted (no reliable baseline)".
        bare = re.sub(r"[\(\[].*", "", val).strip().lower().rstrip(".")
        if bare in TALLY_NOT_COUNTED_SENTINELS:
            if key == "pages" and is_pdf:
                problems.append(
                    "pages may not be 'not-counted' for a PDF source: it is the one tally "
                    "component with a machine baseline (the PDF page count) and must carry a "
                    "real number (a web source may legitimately declare pages: n/a)")
            else:
                parsed[key] = None
                sentinels.append(key)
            continue
        m = _TALLY_VALUE.match(val)
        if not m:
            problems.append(
                f"tally value for {key!r} has no countable number at its head: {val!r} "
                f"(use an integer, optionally annotated, or the 'not-counted' sentinel)")
            continue
        parsed[key] = int(m.group(1))
    if "pages" not in parsed and not any(p.startswith("pages may not") for p in problems):
        problems.append(f"tally is missing a `pages:` count: {raw!r}")
    elif parsed.get("pages") == 0 and is_pdf:
        problems.append("tally claims `pages: 0` (a captured PDF always has >= 1 page)")
    return parsed, problems, sentinels

# Row-level required set for the LIGHTWEIGHT (capture_mode=single_draw) path: there is no
# parity FILE, so the gate validates the prospective `sources` row + the `passages.snippet`
# instead. This relaxes the parity FILE, NEVER the scope (population/geography) or the
# time-series spine (date_published). freshness_contract is checked separately (must be
# frozen|point_in_time), and the snippet must carry the scope (the weld) — both below.
ROW_REQUIRED_SINGLE_DRAW = (
    "source_name", "source_tier", "source_type", "domain", "confidence",
    "population", "geography", "date_published", "date_published_precision",
    "freshness_contract", "status",
)

# The three legal rungs for date_published_precision (parity-template.md:73). 'stated' =
# printed in the document (outranks all); 'pdf_metadata' = PDF /CreationDate fallback;
# 'ingestion_fallback' = no date found, used ingested_at.
LEGAL_PRECISION_RUNGS = ("stated", "pdf_metadata", "ingestion_fallback")


def _date_precision_problems(date_published, precision):
    """Enforce the parity-template.md:72-73 rule that frontmatter precision agrees with the
    date value and uses a legal rung — today documented in prose but unenforced. Takes the two
    values already resolved to stripped strings (each arm uses its own accessor: re_mined
    fields.get().strip(), single_draw _val()). Returns a list of human-readable problems; empty
    means the precision is consistent. Fail-closed: an unknown rung or an over-claimed precision
    is a problem.

    The bare-year guard catches the documented anti-pattern: a value the source stated only as a
    year must NOT borrow a finer rung to imply a month/day the stated date never supplied. 'stated'
    year-only is legal (the doc stated a year); 'ingestion_fallback' is legal (no date found at
    all). 'pdf_metadata' on a year-only date is the borrow we reject: a /CreationDate rung dressing
    up a year-only published date as metadata-precise.

    Year-only appears in TWO forms and BOTH must be guarded: the frontmatter carries the literal
    "YYYY" (re_mined arm), but the db row stores it expanded to "YYYY-01-01" (single_draw arm
    validates a db-shaped row). A guard that only matched bare "YYYY" was a no-op against the
    expanded form the corpus actually stores (every year-only row is "YYYY-01-01"). The Jan-1
    placeholder is exactly the over-claim risk, so it must match too. A real Jan-1 publication
    date would be carried as 'stated' (legal) — only the 'pdf_metadata' borrow is rejected here."""
    problems = []
    if precision and precision not in LEGAL_PRECISION_RUNGS:
        problems.append(
            f"date_published_precision {precision!r} is not a legal rung "
            f"(expected one of {'/'.join(LEGAL_PRECISION_RUNGS)})")
    # Year-only in either the frontmatter form (YYYY) or the db-stored expanded form (YYYY-01-01).
    year_only = re.fullmatch(r"\d{4}", date_published) or re.fullmatch(r"\d{4}-01-01", date_published)
    if year_only and precision == "pdf_metadata":
        problems.append(
            f"date_published {date_published!r} is year-only but precision is "
            f"'pdf_metadata'; a year-only date cannot borrow a finer rung than the stated "
            f"date supplies (parity-template.md:72)")
    return problems


def _parse_frontmatter(text):
    """Minimal flat `key: value` frontmatter parser (NO yaml dependency; the corpus
    frontmatter is flat key:value only). Returns {key: value} for completeness checking.

    Deliberately narrow and fail-loud rather than a partial YAML emulation:
      - the file MUST open with a `---` fence; the block ends at the next `---` line.
      - blank lines and full-line `# comment` lines are skipped.
      - a line beginning with whitespace is a folded/nested value we do NOT support ->
        raise ValueError (caller maps to exit 2) instead of mis-parsing it.
      - split on the FIRST `:` only (URLs and the freshness_contract comment contain ':').
      - the value is stripped of surrounding quotes and any trailing ` # ...` inline comment.
      - present-but-empty (`k:` or `k: ""`) stays as "" so the gate fails it (absent and
        empty both fail the "present and non-empty" contract).
    """
    if not re.match(r"^---[ \t]*\r?\n", text):
        raise ValueError("file does not open with a '---' frontmatter fence")
    m = re.match(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", text, flags=re.DOTALL)
    if not m:
        raise ValueError("frontmatter fence is not closed by a '---' line")
    fields = {}
    for raw_line in m.group(1).splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        if raw_line[:1] in (" ", "\t"):
            raise ValueError(f"unsupported indented/multiline frontmatter line: {raw_line!r}")
        if ":" not in raw_line:
            raise ValueError(f"frontmatter line is not key: value: {raw_line!r}")
        key, value = raw_line.split(":", 1)
        key = key.strip()
        value = value.strip()
        value = re.sub(r"\s+#.*$", "", value)            # drop trailing inline comment
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]                           # strip matching surrounding quotes
        fields[key] = value.strip()
    return fields


def _frontmatter_check_single_draw(args):
    """Lightweight (capture_mode=single_draw) completeness gate. There is no parity FILE, so
    the SAME scope+spine requirements are validated on the prospective `sources` row + the
    `passages.snippet` carried in --row-json. Fail CLOSED, identical posture to the file path:
    a lightweight row missing scope or date_published is blocked exactly as a parity source.

    SCOPE OF WHAT THIS GATE PROVES (read before trusting exit 0):
      - It DOES prove: every required field is present+non-empty, freshness_contract is
        writable, the snippet exists, AND a scope token (population OR geography) appears
        SOMEWHERE in the snippet.
      - It does NOT prove the WELD. "scope token present" is a substring presence check, not
        proof the number is physically inseparable from its scope. A snippet like "In the US
        market overview the figure was 84% authorization rate" passes (the token "US" is
        present) yet is exactly the mis-citation the ethos forbids: the number is severable.
        Proximity-of-number-to-scope is not mechanically decidable here, so this gate does not
        attempt it. The REAL weld enforcement is the human weld-test in posture-rules.md /
        SKILL.md, run per-stat at capture; this gate is the fail-closed presence floor under it.
      - Therefore exit 0 carries `weld: "unverified"` — downstream MUST read it as "fields
        present, weld NOT machine-verified," never as "the weld was checked."

    --row-json is a JSON object: the sources field values (population, geography,
    date_published, ...) plus "snippet" (the passages.snippet text). exit 0 = fields present
    (weld unverified), exit 1 = missing/empty required field OR no scope token in the snippet,
    exit 2 = --row-json absent or unparseable."""
    if not args.row_json:
        _emit({"error": "single_draw frontmatter-check requires --row-json"}, 2)
    try:
        row = json.loads(args.row_json)
        if not isinstance(row, dict):
            raise ValueError("row-json must be a JSON object")
    except (ValueError, TypeError) as e:
        _emit({"error": f"could not parse --row-json: {e}"}, 2)

    def _val(k):
        v = row.get(k)
        return v.strip() if isinstance(v, str) else ("" if v is None else str(v).strip())

    missing = [k for k in ROW_REQUIRED_SINGLE_DRAW if not _val(k)]

    # freshness_contract must be a writable value (mirrors the step-6 fail-closed rule).
    freshness = _val("freshness_contract").lower()
    if freshness and freshness not in ("frozen", "point_in_time"):
        _emit({"capture_mode": "single_draw", "ok": False,
               "reason": f"freshness_contract must be frozen|point_in_time, got {freshness!r}"}, 1)

    # Scope-token presence (NOT a weld proof — see the docstring). For single_draw the snippet
    # IS the only catalogued context, so a snippet with ZERO scope token is a hard fail: the
    # number is plainly bare. But a snippet that DOES contain the token is only "scope token
    # present," not "welded" — the substring can sit in an unrelated clause (the 84% case). So a
    # present token passes the gate as `weld: "unverified"`; the human weld-test is the real gate.
    #
    # Matching is TOKEN-SET OVERLAP, not whole-string substring (fixed 2026-06-07, dev-decisions):
    # the field is a DESCRIPTIVE scope value ("rural outpatient clinic operators", "U.S., Europe,
    # Asia") that legitimately never appears verbatim in prose that says "rural outpatient clinic" /
    # "U.S., Europe and Asia". Requiring the whole field as a substring false-rejected clean welds
    # AND pushed gate-satisfying tokens into the population/geography COLUMNS (corrupting them as
    # filter columns — the column and the snippet serve different masters). So: present if the whole
    # field is in the snippet (the old, still-valid signal) OR any meaningful field word-token
    # (len>=4, non-stopword) appears in the snippet. Still fail-closed: a snippet sharing NO scope
    # word with either field is genuinely bare and rejected.
    snippet = _val("snippet")
    if not snippet:
        missing.append("snippet")
    scope_token_present = False
    if snippet:
        snip_low = snippet.lower()
        _SCOPE_STOP = {"the", "and", "for", "with", "from", "their", "your", "our",
                       "per", "into", "over", "more", "than", "that", "this", "they"}

        def _field_overlaps(field_value):
            if not field_value:
                return False
            fv = field_value.lower()
            if fv in snip_low:                       # whole field present (old signal)
                return True
            for tok in re.findall(r"\w+", fv):       # else any meaningful word-token present
                if len(tok) >= 4 and tok not in _SCOPE_STOP and tok in snip_low:
                    return True
            return False

        pop, geo = _val("population"), _val("geography")
        scope_token_present = _field_overlaps(pop) or _field_overlaps(geo)

    if missing:
        _emit({"capture_mode": "single_draw", "ok": False, "missing": missing,
               "reason": "incomplete lightweight row; fix before the step-6 write (fail-closed)"}, 1)
    if not scope_token_present:
        _emit({"capture_mode": "single_draw", "ok": False,
               "reason": "snippet contains NO scope token (population/geography) at all; the "
                         "number is bare — fix before the step-6 write (fail-closed)"}, 1)
    # date_published_precision must agree with the value and use a legal rung (single_draw arm
    # uses _val to survive non-string row-json values: a JSON number / null date).
    precision_problems = _date_precision_problems(_val("date_published"),
                                                  _val("date_published_precision"))
    if precision_problems:
        _emit({"capture_mode": "single_draw", "ok": False, "problems": precision_problems,
               "reason": "date_published_precision inconsistent with the date value or rung; "
                         "fix before the step-6 write (fail-closed)"}, 1)
    _emit({"capture_mode": "single_draw", "ok": True, "weld": "unverified",
           "reason": "fields present + a scope token appears in the snippet; this is a PRESENCE "
                     "floor, NOT a weld proof. Run the human weld-test (posture-rules.md) before "
                     "the step-6 write — the number must be inseparable from its scope."}, 0)


def cmd_frontmatter_check(args):
    """Completeness gate before the step-6 three-table write. The validation TARGET depends on
    capture_mode and is NEVER skipped, only re-pointed:
      - re_mined (default): the parity FILE's frontmatter (this function below).
      - single_draw (--capture-mode single_draw): the prospective ROW + snippet (--row-json),
        delegated to _frontmatter_check_single_draw.
    Fail CLOSED in both: exit 1 if any required field is absent/empty so the DB rows are never
    committed against an incomplete capture.

    For the file path, original_path is conditional on source_format: a pure-web source
    (source_format=web) may omit it; any local-artifact format (pdf, scanned-image,
    spreadsheet, whitepaper) MUST carry it. source_url is conditional too: a genuinely
    local-only doc (original_path present) may declare it absent with a none-marker
    (SOURCE_URL_NONE_SENTINELS); a none-marker WITHOUT original_path still fails. exit 0 =
    complete, exit 1 = missing/empty required field, exit 2 = the file/row-json is missing or
    cannot be parsed."""
    if getattr(args, "capture_mode", None) == "single_draw":
        return _frontmatter_check_single_draw(args)

    if not args.path:
        _emit({"error": "re_mined frontmatter-check requires a parity file path"}, 2)
    path = Path(args.path)
    if not path.is_file():
        _emit({"error": f"not a file: {path}"}, 2)
    try:
        fields = _parse_frontmatter(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        _emit({"error": f"could not parse frontmatter: {e}"}, 2)

    missing = [k for k in FRONTMATTER_REQUIRED if not fields.get(k, "").strip()]

    # Conditional: original_path required unless this is a pure-web source.
    source_format = fields.get("source_format", "").strip().lower()
    has_original_path = bool(fields.get("original_path", "").strip())
    if source_format != "web" and not has_original_path:
        missing.append("original_path")

    # Conditional: source_url may be declared absent with an explicit none-marker for a genuinely
    # local-only doc (original_path present). A none-marker is non-empty, so it already passed the
    # required-present check above; here we (a) ACCEPT it only when original_path is present, and
    # (b) REJECT it otherwise by re-adding source_url to `missing` (a "none" with no local file has
    # no home for the source). A real URL and a silent blank both pass through unchanged.
    source_url_raw = fields.get("source_url", "").strip()
    source_url_local_only = False
    if source_url_raw.lower() in SOURCE_URL_NONE_SENTINELS:
        if has_original_path:
            source_url_local_only = True
        elif "source_url" not in missing:
            missing.append("source_url")

    if missing:
        _emit({"parity_file": str(path), "ok": False, "missing": missing,
               "reason": "incomplete frontmatter; fix before the step-6 write (fail-closed)"}, 1)
    # date_published_precision must agree with the value and use a legal rung (re_mined arm:
    # fields is a flat string-dict from _parse_frontmatter, so .get().strip() is safe).
    precision_problems = _date_precision_problems(
        fields.get("date_published", "").strip(),
        fields.get("date_published_precision", "").strip())
    if precision_problems:
        _emit({"parity_file": str(path), "ok": False, "problems": precision_problems,
               "reason": "date_published_precision inconsistent with the date value or rung; "
                         "fix before the step-6 write (fail-closed)"}, 1)
    # date_of_data may legitimately have no value (often does, for vendor/undated sources): the
    # field stays required-PRESENT (a silent blank already failed above), but an explicit sentinel
    # is the canonical way to record "no collection date" without inventing a filler that corrupts
    # the column. Surface it so the choice is auditable; the canonical token is "n/a".
    dod = fields.get("date_of_data", "").strip().lower()

    # capture_reconciliation CONTENT check. Presence already passed above; this validates the
    # tally is well-formed and, when the original PDF is supplied, that `pages` matches reality.
    # Fail-closed: a malformed tally is a Gate-A fidelity defect, not a cosmetic nit -- an
    # invented tally is exactly the "looks done" capture the gate exists to catch.
    tally_raw = fields.get("capture_reconciliation", "").strip()
    # `pages` must be a real number for a PDF (it has a machine baseline); a web source has no
    # pages, so `pages: n/a (web)` is the honest declaration there.
    tally, tally_problems, tally_sentinels = _parse_tally(
        tally_raw, is_pdf=(source_format != "web"))
    pages_verified = False
    if not tally_problems and args.original:
        opath = Path(args.original)
        if not opath.is_file():
            _emit({"parity_file": str(path), "error": f"--original not a file: {opath}"}, 2)
        try:
            import pymupdf
            with pymupdf.open(str(opath)) as doc:
                actual_pages = doc.page_count
        except ImportError:
            _emit({"parity_file": str(path),
                   "error": "pymupdf unavailable; cannot verify the pages tally"}, 2)
        except Exception as e:  # unreadable/corrupt original: usage error, never a silent pass
            _emit({"parity_file": str(path),
                   "error": f"could not open --original to verify pages: {e}"}, 2)
        claimed_pages = tally.get("pages")
        if claimed_pages != actual_pages:
            tally_problems.append(
                f"capture_reconciliation claims pages: {claimed_pages} but the original has "
                f"{actual_pages} pages -- count the units, never estimate them")
        else:
            pages_verified = True
    if tally_problems:
        _emit({"parity_file": str(path), "ok": False, "tally_problems": tally_problems,
               "capture_reconciliation": tally_raw,
               "reason": "capture_reconciliation tally is malformed or contradicts the original; "
                         "fix before the step-6 write (fail-closed). Components with no machine "
                         "baseline (sections/tables/figures) may be declared 'not-counted' -- an "
                         "honest not-counted is a value, an invented number is corruption."}, 1)

    out = {"parity_file": str(path), "ok": True,
           "reason": "frontmatter complete; step-6 write may proceed",
           "pages_verified": pages_verified}
    if tally_sentinels:
        out["tally_not_counted"] = sorted(tally_sentinels)
    if dod in DATE_OF_DATA_SENTINELS:
        out["date_of_data_sentinel"] = True
    if source_url_local_only:
        out["source_url_local_only"] = True
    _emit(out, 0)


# --- dispatch ------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(prog="ingest-validate")
    sub = p.add_subparsers(dest="cmd", required=True)

    h = sub.add_parser("hash")
    h.add_argument("path")
    h.add_argument("--basis", choices=["raw", "text"], default="text")
    h.set_defaults(func=cmd_hash)

    c = sub.add_parser("canonical-url")
    c.add_argument("url")
    c.set_defaults(func=cmd_canonical_url)

    f = sub.add_parser("find-source")
    f.add_argument("url")
    f.add_argument("--db", help="default: $LORE_DB, else $LORE_HOME/lore.db")
    f.set_defaults(func=cmd_find_source)

    s = sub.add_parser("slug")
    s.add_argument("name")
    s.set_defaults(func=cmd_slug)

    r = sub.add_parser("reconcile")
    r.add_argument("original")
    r.add_argument("parity")
    r.add_argument("--sidecar", default=None,
                   help="path to the paste-pdf <slug>.paste.json (A.4 baseline); "
                        "defaults to <parity>.paste.json")
    r.add_argument("--web-baseline-words", type=int, default=None,
                   help="capture.py's rendered-text word_count, used as the A.4 baseline for a "
                        "WEB source (non-PDF original). Required for a web original — without it "
                        "the web coverage gate fails closed.")
    r.set_defaults(func=cmd_reconcile)

    cr = sub.add_parser("clean-review")
    cr.add_argument("original")
    cr.add_argument("parity")
    cr.add_argument("--sidecar", default=None,
                    help="paste-pdf <slug>.paste.json; read ONLY to cross-check the paste baseline "
                         "against the independent read (never used AS the baseline). "
                         "Defaults to <parity>.paste.json")
    cr.set_defaults(func=cmd_clean_review)

    t = sub.add_parser("tokens")
    t.add_argument("path")
    t.add_argument("--gate", action="store_true",
                   help="R7 budget gate: exit 1 (payload over_budget='soft') when the estimate "
                        "exceeds R7_TOKEN_FLOOR, or over_budget='unknown' when unestimable; "
                        "exit 0 (over_budget=false) when under. Without --gate, behavior is unchanged.")
    t.set_defaults(func=cmd_tokens)

    pp = sub.add_parser("paste-pdf")
    pp.add_argument("path")
    pp.add_argument("--sidecar", default=None,
                    help="path to write the machine-authored <slug>.paste.json "
                         "(the A.4 total_words baseline reconcile reads)")
    pp.set_defaults(func=cmd_paste_pdf)

    pd = sub.add_parser("pubdate")
    pd.add_argument("path")
    pd.set_defaults(func=cmd_pubdate)

    su = sub.add_parser("source-url")
    su.add_argument("path")
    su.add_argument("--ping", action="store_true",
                    help="run ONE hardened reachability probe (HEAD, no redirects, private "
                         "hosts blocked) and record live|gated|dead. Never blocks; only runs "
                         "when a source_url was found. Without --ping, reachability='unchecked'.")
    su.set_defaults(func=cmd_source_url)

    sc = sub.add_parser("snapshot-check")
    sc.add_argument("path",
                    help="path to the T3 snapshot sources/.<slug>.pre-reingest.md; "
                         "exit 0 if present+non-empty, exit 1 (block teardown) otherwise")
    sc.set_defaults(func=cmd_snapshot_check)

    vs = sub.add_parser("validate-scope")
    vs.add_argument("--client-scope", default=None,
                    help="proposed client slug; empty/absent = public. Fail-closed against "
                         "the allowed-set; exit 1 on an unknown slug.")
    vs.add_argument("--audience", default=None,
                    help="proposed audience; empty/absent defaults to 'research'. Fail-closed "
                         "against {research,internal-ops,competitive-intel,marketing}; exit 1 "
                         "on an unknown value.")
    vs.set_defaults(func=cmd_validate_scope)

    vc = sub.add_parser("validate-capture-mode")
    vc.add_argument("--capture-mode", dest="capture_mode", default=None,
                    help="proposed capture_mode; empty/absent defaults to 're_mined'. Fail-closed "
                         "against {single_draw, re_mined}; exit 1 on an unknown value (e.g. the "
                         "'single-draw' typo) so it cannot silently route to the heavy default.")
    vc.set_defaults(func=cmd_validate_capture_mode)

    fc = sub.add_parser("frontmatter-check")
    fc.add_argument("path", nargs="?",
                    help="path to the parity <slug>.md (re_mined path); exit 0 if every required "
                         "frontmatter field is present+non-empty (original_path conditional on "
                         "source_format), exit 1 (block the step-6 write) on any missing/empty "
                         "field, exit 2 on a missing/unparseable file. Omitted for single_draw.")
    fc.add_argument("--capture-mode", dest="capture_mode", choices=("re_mined", "single_draw"),
                    default="re_mined",
                    help="re_mined (default): validate the parity FILE. single_draw: validate the "
                         "prospective ROW + snippet from --row-json (no parity file exists).")
    fc.add_argument("--original", dest="original",
                    help="OPTIONAL. Path to the original PDF; when given, the "
                         "capture_reconciliation `pages:` count is checked against the PDF's real "
                         "page count and a mismatch exits 1. NOT required and NOT part of the "
                         "step-6 gate: reconcile A.1 already derives page coverage from the "
                         "`(pNN)` anchors and catches a real truncation on its own (verified "
                         "2026-07-29 -- a simulated 14-of-28-page truncation was caught by A.1 "
                         "with no tally involved, and A.1 independently accounts for every page on "
                         "24 of 26 corpus PDFs). Use this only when you want the human-readable "
                         "tally spot-checked; it is a convenience, not a fidelity gate.")
    fc.add_argument("--row-json", dest="row_json",
                    help="single_draw only: JSON object of the prospective sources field values "
                         "(population, geography, date_published, freshness_contract, ...) plus "
                         "\"snippet\" (the passages.snippet). The gate asserts scope + spine are "
                         "present and the snippet carries the scope (the weld).")
    fc.set_defaults(func=cmd_frontmatter_check)
    return p


def main():
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

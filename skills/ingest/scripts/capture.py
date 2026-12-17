#!/usr/bin/env python3
"""capture: R1 render-only capture for /lore:ingest.

This is a PURE render + fidelity-classify step. It does NOT transcribe, summarize, or
analyze (that is Opus's job at Gate A/B). It obtains the faithful rendered text of a URL
and decides one thing: did capture succeed, or which R10 failure category applies?

Pipeline (R1): plain fetch -> headless Chromium render -> classify. On a faithful-capture
failure it returns a structured reason so the SKILL.md can raise the R10 pause/prompt.

Output: JSON to stdout. Exit code:
  0 = faithful capture (rendered_text written to --out; proceed to transcription). The payload
      also carries a PROPOSED freshness_contract (point_in_time by default; frozen only for an
      archive/snapshot host) + prompt_human + freshness_reasoning. A URL NEVER auto-resolves to
      frozen -- the SKILL confirms with the human.
  1 = capture failure (the JSON 'failure' object says which R10 category + what was tried)
  2 = usage / unexpected error
  3 = EXCLUDED (R-LEGAL): primary legal/regulatory source, only when the user opted in
      ("exclude_primary_legal": true in $LORE_HOME/config.json; off by default). No capture, no row -- the SKILL
      raises the R-LEGAL pause and leaves it to be handled outside lore. The refusal is appended to the
      exclusion ledger (excluded.log.jsonl) so a re-point at the same URL is idempotently
      refused. The legal gate runs BEFORE render (and again on the post-redirect final URL).

The rendered text is the basis for the R2 text-hash (ingest_validate hash --basis text).
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

try:
    import fcntl  # POSIX advisory locking (macOS/Linux); absent on Windows.
except ImportError:  # pragma: no cover - non-POSIX
    fcntl = None

# R10 word-count floors (plan R10 table).
SPA_EMPTY_WORDS = 50          # below this after render = SPA-no-body / empty
SOFT_PAYWALL_WORDS = 120      # low body + login markers = ambiguous soft paywall
EXTRACT_MISMATCH_RATIO = 5    # visible words / extracted words, for short extracts only
RENDER_TIMEOUT_MS = 30000
SETTLE_TIMEOUT_MS = 10000     # extra wait for network idle after load

LOGIN_PATH_RE = re.compile(r"(login|signin|sign-in|account|subscribe)", re.I)
PAYWALL_MARKERS = re.compile(
    r"(tp-modal|piano|regwall|paywall|meteredContent|subscribe to read)", re.I)
SPA_MARKERS = re.compile(r"(__NEXT_DATA__|data-reactroot|id=[\"']root[\"']|id=[\"']app[\"'])")

# --- Freshness contract + R-LEGAL gate (2026-05-31) ---------------------------------------
# The exclusion ledger: an append-only jsonl of legal/regulatory refusals (NOT a DB table).
# Path is relative to $LORE_HOME (the corpus root), same convention as parity_file_path.
# The SKILL passes --ledger explicitly. Default below is a best-effort relative path for
# standalone runs/tests.
DEFAULT_LEDGER = "excluded.log.jsonl"


def _config():
    home = os.path.expanduser(os.environ.get("LORE_HOME", "~/lore"))
    try:
        with open(os.path.join(home, "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def exclude_primary_legal():
    """Opt-in: the R-LEGAL refusal runs only when $LORE_HOME/config.json sets
    "exclude_primary_legal": true. Off by default, so legal and policy researchers can
    ingest statutes, rules and opinions like any other source."""
    return _config().get("exclude_primary_legal", False) is True


def fallback_advice():
    """What to do when lore's own browser can't read a page. The user picks the reader once
    ("web_fallback" in config.json); unset means ask, since Firecrawl spends their credits."""
    readers = _config().get("web_fallback")
    if not readers:
        return {"web_fallback": None, "next_step": (
            "lore's browser could not read this page. No fallback reader is chosen yet: ask the "
            "user which to use (pipeline-core step 1, 'Choosing a reader')")}
    return {"web_fallback": readers, "next_step": (
        f"lore's browser could not read this page. Try the user's chosen reader(s) in order: "
        f"{', '.join(readers)}. If none works, flag it NOT AVAILABLE TO LORE")}


# The wall has TWO host tiers (see detect_legal). Commentary ABOUT law (law-firm blogs,
# journalism) is in NEITHER -- it is a normal source.
#
# TIER 1 -- PURE-LEGAL HOSTS: the host serves ONLY primary statute/reg/court text, so a host
# match alone refuses. No non-legal content lives here to false-refuse.
LEGAL_PURE_HOST_RE = re.compile(
    r"(^|\.)("
    r"congress\.gov|govinfo\.gov|federalregister\.gov|ecfr\.gov|regulations\.gov|"
    r"supremecourt\.gov|uscourts\.gov|"
    r"legislation\.gov\.uk|"
    r"eur-lex\.europa\.eu|curia\.europa\.eu"
    r")$",
    re.I)
# TIER 2 -- GENERIC / MIXED-AGENCY GOV HOSTS: these publish BOTH primary rule text AND
# non-legal reports, stats, news. A host match here is NOT sufficient; refusal additionally
# requires a legal PATH/NUMBER signal (see detect_legal). This is the blanket gov net, demoted
# from auto-refuse to "needs a path signal" so census/nist/nasa/gov.uk-services ingest.
LEGAL_AGENCY_HOST_RE = re.compile(
    r"(^|\.)("
    r"ftc\.gov|sec\.gov|cfpb\.gov|justice\.gov|edpb\.europa\.eu"
    r")$|\.gov$|\.gov\.[a-z]{2}$|\.gouv\.[a-z]{2}$",
    re.I)
# Legal PATH signal: a statute/rule/opinion/docket path segment. Used to qualify a TIER-2
# host. /rules|/rulemaking|/legal-library|/final cover agency primary-rule text (e.g.
# ftc.gov/legal-library/.../rules, sec.gov/rules/final/...).
LEGAL_PATH_RE = re.compile(
    r"(/statute|/u-?s-?code|/cfr/|/celex|/eli/|/legislation/|/bill/|/public-law|"
    r"/opinions?/|/case-?law|/docket|/rule-?making|/rules?/|/rules$|/legal-library|/final/)",
    re.I)
# STRONG subset: unambiguously primary-legal regardless of host (a statute number / USC /
# CELEX / CFR / docket is not something a vendor blog has). Used for the NON-gov path so the
# broad /rules|/final agency tokens above do NOT refuse a vendor's /rules/ page.
LEGAL_STRONG_PATH_RE = re.compile(
    r"(/statute|/u-?s-?code|/cfr/|/celex|/eli/|/public-law|/case-?law|/docket)", re.I)
# CELEX / docket / public-law number patterns in URL or title.
LEGAL_NUMBER_RE = re.compile(
    r"\b(celex[:\s]?\d|\d{1,2}\s*U\.?S\.?C\.?\s*§|public\s+law\s+\d|"
    r"\d{1,4}/\d{2,4}/E[CU])\b", re.I)

# Hosts that are immutable snapshots by construction -> URL may propose `frozen`.
ARCHIVE_HOST_RE = re.compile(r"(^|\.)(web\.archive\.org|archive\.org|perma\.cc)$", re.I)


def _emit(payload, code):
    print(json.dumps(payload, ensure_ascii=False))
    sys.exit(code)


def _failure(category, signal, tried, prompt_human=False):
    return {
        "ok": False,
        "failure": {
            "category": category,
            "signal": signal,
            "what_was_tried": tried,
            "prompt_human": prompt_human,
        },
    }


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_url(url):
    """Idempotency key for the ledger. Conservative on purpose: trivial variants of the same
    legal doc MUST collapse to one key or a re-point would silently re-open the legal wall.
    Normalizes: scheme forced to https (http/https are the same doc); host via p.hostname
    (drops userinfo + lowercases) with the default port dropped; path percent-decoded,
    casefolded, trailing-slash stripped; query + fragment discarded."""
    p = urlparse(url.strip())
    host = (p.hostname or "").lower()
    if p.port and p.port not in (80, 443):
        host = f"{host}:{p.port}"
    path = unquote(p.path or "").casefold().rstrip("/")
    return f"https://{host}{path}"


def ledger_lookup(ledger_path, url):
    """Return the prior refusal dict if this canonical URL was already excluded, else None.
    A malformed ledger line is a LOUD failure (raise), never a silent miss -- otherwise a
    corrupt ledger would silently re-open the legal wall. ONE exception: a torn FINAL line
    (interrupted append) is tolerated, since otherwise a single torn write would permanently
    brick every future lookup (self-DoS of the wall). A malformed line FOLLOWED by any valid
    line still fails loud -- that is mid-file corruption, not a torn tail."""
    if not ledger_path:
        return None
    p = Path(ledger_path)
    if not p.exists():
        return None
    key = canonical_url(url)
    lines = [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines()]
    nonempty = [(i, ln) for i, ln in enumerate(lines) if ln]
    match = None
    for pos, (i, line) in enumerate(nonempty):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            if pos == len(nonempty) - 1:
                break  # torn trailing line: tolerate (interrupted append), stop scanning
            raise      # malformed line with valid lines after it: real corruption, fail loud
        if rec.get("canonical_url") == key:
            match = rec
    return match


def ledger_append(ledger_path, url, host, reason):
    """Append one refusal record under an exclusive advisory lock + fsync. The lock serializes
    concurrent appends (no interleaved/torn lines); the fsync forces the line to disk before
    we report the refusal, so a crash right after exit 3 still leaves a complete ledger entry
    for the idempotency check. flock is POSIX-only; skipped gracefully where absent."""
    rec = {
        "canonical_url": canonical_url(url),
        "url": url,
        "host": host,
        "reason": reason,
        "excluded_at": _now_iso(),
    }
    Path(ledger_path).parent.mkdir(parents=True, exist_ok=True)
    with Path(ledger_path).open("a", encoding="utf-8") as fh:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        finally:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    return rec


def _emit_legal_exclusion(ledger, url, signal, final_url=None):
    """Single source of truth for the R-LEGAL refusal: append to the ledger, then emit the
    excluded payload + exit 3. Both gates (pre-render input URL and post-render final URL)
    call this so the refusal SHAPE -- the wall's contract with the SKILL (which branches on
    excluded.category == 'R-LEGAL' and reads route_to/reason) -- lives in exactly one place.
    `final_url` set => post-redirect detection (annotate the signal + carry final_url)."""
    refused_url = final_url or url
    host = (urlparse(refused_url).netloc or "").lower()
    rec = ledger_append(ledger, refused_url, host, signal)
    excluded = {
        "category": "R-LEGAL",
        "idempotent": False,
        "reason": signal,
        "excluded_at": rec["excluded_at"],
        "signal": (f"{signal} (detected on final URL after redirect)"
                   if final_url else signal),
        "prompt_human": True,  # human confirms primary-legal; may downgrade a false positive
        "route_to": "outside-lore",
    }
    payload = {"ok": False, "outcome": "excluded", "excluded": excluded, "url": url}
    if final_url:
        payload["final_url"] = final_url
    _emit(payload, 3)


def detect_legal(url, title=""):
    """Heuristic primary-legal detector. Returns (is_legal_primary, signal) where
    is_legal_primary means: propose `excluded` + R-LEGAL pause. Three refusal paths, in order
    of confidence:
      1. PURE-LEGAL HOST (congress.gov, eur-lex, supremecourt.gov...) -> refuse on host alone;
         the host serves only primary text, nothing non-legal to false-refuse.
      2. AGENCY/GENERIC GOV HOST (ftc.gov, sec.gov, *.gov, gov.uk...) -> refuse ONLY with a
         legal PATH/NUMBER signal. These hosts mix primary rules with reports/stats/news, so a
         bare host match is NOT primary-legal (census.gov stats, nasa.gov news ingest normally).
      3. NON-GOV HOST -> refuse only on a STRONG path/number signal (statute/USC/CELEX/CFR/
         docket). The broad /rules|/final tokens are agency-only and deliberately NOT honored
         off a gov host (a vendor's /rules/ page is not a statute).
    Commentary ABOUT law (law-firm blog, journalism) matches none of these -- a normal source
    whose contract is judged like any other."""
    host = (urlparse(url).netloc or "").lower()
    hay = f"{url} {title}"
    if LEGAL_PURE_HOST_RE.search(host):
        return True, f"pure-legal host: {host}"
    has_path = bool(LEGAL_PATH_RE.search(url))
    has_number = bool(LEGAL_NUMBER_RE.search(hay))
    if LEGAL_AGENCY_HOST_RE.search(host):
        if has_path or has_number:
            return True, f"agency/gov host ({host}) + legal path/number signal"
        return False, ""  # bare agency/gov host: non-legal content, ingest normally
    # Non-gov host: refuse only on a STRONG (statute/USC/CELEX/CFR/docket) signal.
    if LEGAL_STRONG_PATH_RE.search(url) or has_number:
        return True, "statute/docket/CELEX pattern in URL or title (no primary host)"
    return False, ""


def propose_contract(url):
    """Propose a freshness_contract for a URL-origin source + whether to prompt the human.
    HARD RULE: a URL never auto-resolves to `frozen`. The dangerous direction is false-frozen
    (a live URL that silently changes but wears the never-re-read promise). So:
      - archive/perma snapshot host -> propose `frozen` (the snapshot IS the permanence),
        but still prompt (human confirms the snapshot is the intended artifact).
      - everything else URL-origin -> propose `point_in_time` (prompt; this is the safe default
        and the human can confirm with one key).
    A URL that resolves to a downloadable dated artifact (PDF behind a DOI/landing page) is
    handled by the SKILL re-running detection on the RESOLVED artifact path, not here."""
    host = (urlparse(url).netloc or "").lower()
    if ARCHIVE_HOST_RE.search(host):
        return {
            "freshness_contract": "frozen",
            "prompt_human": True,
            "freshness_reasoning": (
                f"archive/snapshot host ({host}): the captured snapshot is immutable by "
                "construction. Confirm this archived snapshot is the artifact you want."),
        }
    return {
        "freshness_contract": "point_in_time",
        "prompt_human": True,
        "freshness_reasoning": (
            "live URL: content can change silently. Defaulting to point_in_time (captured as a "
            "dated snapshot). A URL never auto-resolves to frozen -- confirm or override."),
    }


def extract_main_text(html):
    """Boilerplate-removed main text (the R10 word-count basis). trafilatura first
    (F1 ~0.96), then a crude tag-strip fallback so the script never hard-crashes."""
    try:
        import trafilatura
        text = trafilatura.extract(html, include_comments=False, include_tables=True)
        if text:
            return text
    except Exception:
        pass
    stripped = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    stripped = re.sub(r"(?s)<[^>]+>", " ", stripped)
    return re.sub(r"\s+", " ", stripped).strip()


def _meta_content(html, attr, value):
    """Return the `content` of a <meta {attr}="{value}" content="..."> tag, or "" if absent.
    Tolerant of attribute order (content before or after the property/name) and quote style."""
    # property/name first, then content
    m = re.search(
        rf'<meta[^>]*\b{attr}=["\']{re.escape(value)}["\'][^>]*\bcontent=["\']([^"\']*)["\']',
        html, re.I)
    if m:
        return m.group(1).strip()
    # content first, then property/name
    m = re.search(
        rf'<meta[^>]*\bcontent=["\']([^"\']*)["\'][^>]*\b{attr}=["\']{re.escape(value)}["\']',
        html, re.I)
    return m.group(1).strip() if m else ""


def extract_meta(html):
    """Pull the load-bearing metadata that the rendered-text floor drops: JSON-LD
    datePublished/dateModified/headline + OpenGraph og:title / article:published_time. Both are
    reliably in the page <head> and both are hand-grepped by every web worker today (Gate B
    verbatim title; pubdate resolution). Returns a stable-key dict; absent values are "".
    Never raises — a malformed JSON-LD block degrades to the og fallback, not a crash. These are
    CANDIDATES (leads), resolved against the live source per "dates are leads, not facts"."""
    import json as _json

    date_published = ""
    date_modified = ""
    jsonld_headline = ""

    # JSON-LD: scan every ld+json block; first one carrying the fields wins. A block may be a
    # single object or a list / @graph of objects.
    for blk in re.findall(
            r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
            html, re.I | re.S):
        try:
            data = _json.loads(blk.strip())
        except Exception:
            continue
        candidates = []
        if isinstance(data, dict):
            candidates = data.get("@graph", [data]) if "@graph" in data else [data]
        elif isinstance(data, list):
            candidates = data
        for obj in candidates:
            if not isinstance(obj, dict):
                continue
            if not date_published and obj.get("datePublished"):
                date_published = str(obj["datePublished"]).strip()
            if not date_modified and obj.get("dateModified"):
                date_modified = str(obj["dateModified"]).strip()
            if not jsonld_headline and obj.get("headline"):
                jsonld_headline = str(obj["headline"]).strip()
        if date_published and jsonld_headline:
            break

    # OpenGraph / article meta fallback for dates; og:title is its own field.
    if not date_published:
        date_published = _meta_content(html, "property", "article:published_time")
    if not date_modified:
        date_modified = _meta_content(html, "property", "article:modified_time")
    og_title = _meta_content(html, "property", "og:title")

    return {
        "date_published_candidate": date_published,
        "date_modified": date_modified,
        "og_title": og_title,
        "jsonld_headline": jsonld_headline,
    }


def render(url):
    """Return (final_url, html, rendered_text) or raise with a transport reason."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout, sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            resp = page.goto(url, wait_until="load", timeout=RENDER_TIMEOUT_MS)
            try:  # let late JS settle, but busy pages never go idle: take what has rendered
                page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
            except PlaywrightTimeout:
                pass
            status = resp.status if resp else None
            final_url = page.url
            html = page.content()
            body_text = page.inner_text("body") if page.query_selector("body") else ""
            return status, final_url, html, body_text
        finally:
            browser.close()


def classify(url, status, final_url, html, body_text):
    """Apply the R10 detection table. Returns a payload dict + exit code."""
    main_text = extract_main_text(html)
    words = len(main_text.split())
    tried = f"plain fetch + headless Chromium render of {url}"

    # 2. 404 / 410
    if status in (404, 410):
        return _failure("404/410", f"HTTP {status}", tried), 1
    # 4. refused. 401/403 is usually a bot block, not a paywall: free pages return it to a
    #    headless browser too, so the page may still be readable another way.
    if status in (401, 403, 429):
        return _failure("blocked", f"HTTP {status}", tried), 1
    if status == 402:
        return _failure("hard_paywall", f"HTTP {status}", tried), 1
    # 3. redirect to login/home
    if final_url != url and (LOGIN_PATH_RE.search(final_url) or
                             re.match(r"https?://[^/]+/?$", final_url)):
        return _failure("redirect_login_home",
                        f"final URL {final_url} differs and matches login/root", tried), 1

    has_login = bool(PAYWALL_MARKERS.search(html)) or "type=\"password\"" in html or \
        "type='password'" in html
    has_spa_markers = bool(SPA_MARKERS.search(html))

    # 6. SPA no-body (confirmed AFTER render): still near-empty = real failure
    if words < SPA_EMPTY_WORDS and has_spa_markers:
        return _failure("spa_no_body",
                        f"only {words} words after render + SPA markers present", tried), 1
    # 5. soft paywall / login wall: low body + login markers = ambiguous -> human prompt
    if words < SOFT_PAYWALL_WORDS and has_login:
        return _failure("soft_paywall",
                        f"{words} words + login/paywall markers (ambiguous)", tried,
                        prompt_human=True), 1
    # generic empty (no SPA markers but no content) -> human prompt, could be a stub
    if words < SPA_EMPTY_WORDS:
        return _failure("empty_or_stub",
                        f"only {words} extracted words, no clear cause", tried,
                        prompt_human=True), 1

    payload = {
        "ok": True,
        "status": status,
        "final_url": final_url,
        "word_count": words,
        "rendered_text_len": len(body_text),
    }
    # Load-bearing metadata the rendered-text floor drops (JSON-LD date/headline + og:title).
    # Emitting it here removes the hand-grep every web worker does. Values are CANDIDATES
    # (leads), resolved against the live source before they enter the corpus.
    payload.update(extract_meta(html))
    # Thin-render signal (non-blocking): a faithful render that cleared the failure floors
    # but is still suspiciously thin (in [SPA_EMPTY_WORDS, SOFT_PAYWALL_WORDS) WITH SPA
    # markers) likely lost JS-rendered content. Nudge the model to escalate to Firecrawl by
    # signal, not pure judgment. This does NOT change the pass/fail decision.
    if SPA_EMPTY_WORDS <= words < SOFT_PAYWALL_WORDS and has_spa_markers:
        payload["thin_render_signal"] = True
        payload["thin_render_reason"] = (
            f"{words} words after render with SPA markers present (in the thin band "
            f"[{SPA_EMPTY_WORDS},{SOFT_PAYWALL_WORDS})); consider Firecrawl escalation")
    # Same signal when the extractor kept a sliver of a page that rendered much more text:
    # usually a cookie banner or menu was captured instead of the body.
    visible_words = len(body_text.split())
    if words < SOFT_PAYWALL_WORDS and visible_words >= EXTRACT_MISMATCH_RATIO * words:
        payload["thin_render_signal"] = True
        payload["used_visible_text"] = True   # cmd_url writes body_text, not the sliver
        payload["word_count"] = visible_words
        payload["thin_render_reason"] = (
            f"the extractor kept {words} of {visible_words} visible words (often a cookie banner), "
            "so the full visible text was saved, menus included. Check the body is there")
    return payload, 0


def cmd_url(args):
    url = args.url
    ledger = args.ledger or DEFAULT_LEDGER

    # --- R-LEGAL gate (opt-in) runs FIRST, before any render. Two checks, in order: ---
    legal_gate = exclude_primary_legal()
    # 1. Idempotency: already-excluded URL short-circuits (no re-render, no re-detect).
    prior = ledger_lookup(ledger, url) if legal_gate else None
    if prior is not None:
        _emit({
            "ok": False,
            "outcome": "excluded",
            "excluded": {
                "category": "R-LEGAL",
                "idempotent": True,
                "reason": prior.get("reason", "previously excluded"),
                "previously_excluded_at": prior.get("excluded_at"),
                "signal": "URL present in exclusion ledger",
            },
            "url": url,
        }, 3)
    # 2. Primary-legal detection on the URL/title (refuse even if it would capture cleanly).
    is_legal, legal_signal = detect_legal(url, args.title or "") if legal_gate else (False, "")
    if is_legal:
        _emit_legal_exclusion(ledger, url, legal_signal)

    try:
        status, final_url, html, body_text = render(url)
    except Exception as e:
        msg = str(e)
        if re.search(r"ERR_NAME_NOT_RESOLVED|ERR_CONNECTION_REFUSED|ENOTFOUND|ECONNREFUSED", msg):
            cat = "dead_link"
        elif re.search(r"net::ERR|[Tt]imeout", msg):  # live site, dropped or stalled the browser
            cat = "no_response"
        else:
            cat = "render_error"
        _emit({**_failure(cat, msg[:200], f"headless Chromium render of {url}",
                          prompt_human=(cat == "render_error")), **fallback_advice()}, 1)

    # Post-redirect legal re-check runs IMMEDIATELY after render, on EVERY exit code -- a URL
    # that 302s into a legal host AND also trips a capture-failure classifier (thin body,
    # paywall) must still be refused as R-LEGAL and recorded in the ledger, not reported as an
    # ordinary R10 failure that leaves no idempotent entry. Gating this on code==0 left that hole.
    if legal_gate and final_url != url:
        is_legal, legal_signal = detect_legal(final_url, args.title or "")
        if is_legal:
            _emit_legal_exclusion(ledger, url, legal_signal, final_url=final_url)

    payload, code = classify(url, status, final_url, html, body_text)
    if code == 0:
        payload.update(propose_contract(final_url))
    if payload.get("thin_render_signal") or (
            code == 1 and payload["failure"]["category"] != "404/410"):
        payload.update(fallback_advice())
    # write the rendered main text for the transcription step + R2 hash
    if code == 0 and args.out:
        main_text = body_text if payload.get("used_visible_text") else extract_main_text(html)
        Path(args.out).write_text(main_text, encoding="utf-8")
        payload["out"] = args.out
        # also keep the raw rendered HTML alongside if requested
        if args.html_out:
            Path(args.html_out).write_text(html, encoding="utf-8")
            payload["html_out"] = args.html_out
    payload["url"] = url
    _emit(payload, code)


def build_parser():
    p = argparse.ArgumentParser(prog="capture")
    sub = p.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("url", help="render + classify a URL")
    u.add_argument("url")
    u.add_argument("--out", help="write extracted main text here (the transcription + hash basis)")
    u.add_argument("--html-out", help="also write the raw rendered HTML here")
    u.add_argument("--ledger", help="path to excluded.log.jsonl (default: ./excluded.log.jsonl)")
    u.add_argument("--title", default="", help="known page/source title (sharpens legal detection)")
    u.set_defaults(func=cmd_url)
    return p


def main():
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

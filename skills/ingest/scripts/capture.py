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
      frozen -- the SKILL confirms with the human. `legal_source: true` marks primary law, whose
      status the SKILL must record (legal_status.py).
  1 = capture failure (the JSON 'failure' object says which R10 category + what was tried)
  2 = usage / unexpected error

The rendered text is the basis for the R2 text-hash (ingest_validate hash --basis text).
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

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


def _config():
    home = os.path.expanduser(os.environ.get("LORE_HOME", "~/lore"))
    try:
        with open(os.path.join(home, "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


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


# Primary-law detection (see detect_legal). Commentary ABOUT law (law-firm blogs, journalism)
# matches neither tier.
#
# TIER 1 -- PURE-LEGAL HOSTS: serve only primary statute/reg/court text; the host alone decides.
LEGAL_PURE_HOST_RE = re.compile(
    r"(^|\.)("
    r"congress\.gov|govinfo\.gov|federalregister\.gov|ecfr\.gov|regulations\.gov|"
    r"supremecourt\.gov|uscourts\.gov|"
    r"legislation\.gov\.uk|"
    r"eur-lex\.europa\.eu|curia\.europa\.eu"
    r")$",
    re.I)
# TIER 2 -- GENERIC / MIXED-AGENCY GOV HOSTS: publish rules AND reports, stats, news, so a
# legal PATH/NUMBER signal is needed as well.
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
# broad /rules|/final agency tokens above do NOT flag a vendor's /rules/ page.
LEGAL_STRONG_PATH_RE = re.compile(
    r"(/statute|/u-?s-?code|/cfr/|/celex|/eli/|/public-law|/case-?law|/docket|"
    r"/supremecourt/text/)", re.I)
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


def detect_legal(url, title=""):
    """Heuristic primary-law detector. Returns (is_primary_law, signal).
      1. PURE-LEGAL HOST (congress.gov, eur-lex, supremecourt.gov...): the host alone decides.
      2. AGENCY/GENERIC GOV HOST (ftc.gov, *.gov, gov.uk...): needs a legal PATH/NUMBER signal.
      3. ANY OTHER HOST: needs a STRONG signal (statute/USC/CELEX/CFR/docket).
    Commentary about law matches none of these."""
    host = (urlparse(url).netloc or "").lower()
    hay = f"{url} {title}"
    if LEGAL_PURE_HOST_RE.search(host):
        return True, f"pure-legal host: {host}"
    has_path = bool(LEGAL_PATH_RE.search(url))
    has_number = bool(LEGAL_NUMBER_RE.search(hay))
    if LEGAL_AGENCY_HOST_RE.search(host):
        if has_path or has_number:
            return True, f"agency/gov host ({host}) + legal path/number signal"
        return False, ""  # bare agency/gov host: non-legal content
    # Non-gov host: only a STRONG (statute/USC/CELEX/CFR/docket) signal counts.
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

    payload, code = classify(url, status, final_url, html, body_text)
    if code == 0:
        payload.update(propose_contract(final_url))
        is_legal, signal = detect_legal(final_url, args.title)
        if is_legal:
            payload.update(legal_source=True, legal_signal=signal)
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
    u.add_argument("--title", default="", help="known page/source title (sharpens legal detection)")
    u.set_defaults(func=cmd_url)
    return p


def main():
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

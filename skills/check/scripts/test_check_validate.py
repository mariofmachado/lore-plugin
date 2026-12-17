#!/usr/bin/env python3
"""Standalone tests for check_validate.py (no pytest; run: python3 test_check_validate.py)."""
import hashlib
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from check_validate import validate, _is_stale, main

HEADER = """artifact: /tmp/draft.md
artifact_sha256: e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
date: 2026-06-11
mode: verify
corpus_scope: public+research
destination: internal
gate_f_run: n/a
status: {status}

"""


def block(cid="C1", **kw):
    f = {
        "claim": '"47% of the Philippine population is unbanked (GCash, Oct 2024)"',
        "location": "line 12",
        "class": "QUANT",
        "verdict": "RESOLVED",
        "passage": "source 30 / passage 101",
        "scope_match": "denominator + geography + as-of date confirmed",
        "regrounded": "parity (frozen)",
        "disposition": "n/a",
        "note": "",
    }
    f.update(kw)
    lines = "\n".join(f"{k}: {v}" for k, v in f.items())
    return f"## {cid}\n{lines}\n\n"


def test_all_resolved_is_publishable():
    code, _ = validate(HEADER.format(status="PASS") + block())
    assert code == 0, code


def test_unresolved_with_queue_disposition_is_open():
    text = (HEADER.format(status="HARD-STOP") + block()
            + block("C2", verdict="UNRESOLVED", passage="none",
                    scope_match="n/a", regrounded="n/a", disposition="queue"))
    code, msgs = validate(text)
    assert code == 1, (code, msgs)


def test_unresolved_without_disposition_is_malformed():
    text = HEADER.format(status="OPEN") + block(
        verdict="UNRESOLVED", passage="none", scope_match="n/a",
        regrounded="n/a", disposition="n/a")
    code, _ = validate(text)
    assert code == 2, code


def test_resolved_missing_passage_is_malformed():
    code, _ = validate(HEADER.format(status="PASS") + block(passage="none"))
    assert code == 2, code


def test_status_pass_with_open_claims_is_malformed():
    text = HEADER.format(status="PASS") + block(
        verdict="UNRESOLVED", passage="none", scope_match="n/a",
        regrounded="n/a", disposition="escalate")
    code, _ = validate(text)
    assert code == 2, code


def test_dropped_is_open_not_publishable():
    text = (HEADER.format(status="HARD-STOP") + block()
            + block("C2", verdict="DROPPED", passage="none",
                    scope_match="n/a", regrounded="n/a"))
    code, msgs = validate(text)
    assert code == 1, (code, msgs)


def test_scope_mismatch_cannot_be_queued():
    text = HEADER.format(status="HARD-STOP") + block(
        verdict="SCOPE-MISMATCH", passage="source 30 / passage 101",
        scope_match="n/a", regrounded="n/a", disposition="queue")
    code, _ = validate(text)
    assert code == 2, code


def test_outward_without_gate_f_is_malformed():
    text = (HEADER.format(status="PASS")
            .replace("destination: internal", "destination: outward")) + block()
    code, _ = validate(text)
    assert code == 2, code


def test_unknown_class_is_malformed():
    code, _ = validate(HEADER.format(status="PASS") + block(**{"class": "NUMBER"}))
    assert code == 2, code


def test_missing_header_field_is_malformed():
    text = "artifact: x\nstatus: PASS\n\n" + block()
    code, _ = validate(text)
    assert code == 2, code


def test_duplicate_verdict_key_is_malformed():
    # A second verdict line must NOT silently override the first (last-wins
    # laundering): an UNRESOLVED claim cannot be flipped to RESOLVED by appending
    # a duplicate key. Adversarial repro — a hand-edited/corrupted ledger.
    blk = ("## C1\n"
           'claim: "unsourced number that should hard-stop"\n'
           "location: line 1\n"
           "class: QUANT\n"
           "verdict: UNRESOLVED\n"
           "verdict: RESOLVED\n"
           "passage: source 9 / passage 1\n"
           "scope_match: confirmed\n"
           "regrounded: parity (frozen)\n"
           "disposition: queue\n"
           "note:\n\n")
    code, _ = validate(HEADER.format(status="PASS") + blk)
    assert code == 2, code


def test_malformed_claim_heading_is_malformed():
    # A "## C1a" line is not a clean split point; its body must NOT be absorbed
    # into the prior claim (where a trailing "verdict: RESOLVED" would override an
    # open claim). Any "## C..."-shaped line that is not exactly "## C<digits>"
    # is a structural error.
    text = (HEADER.format(status="PASS")
            + "## C1\n"
              'claim: "unsourced number - must hard stop"\n'
              "location: line 1\n"
              "class: QUANT\n"
              "verdict: UNRESOLVED\n"
              "disposition: queue\n\n"
              "## C1a\n"
              "verdict: RESOLVED\n"
              "passage: source 9 / passage 1\n"
              "scope_match: confirmed\n"
              "regrounded: parity (frozen)\n\n")
    code, _ = validate(text)
    assert code == 2, code


def test_stale_detected_when_artifact_hash_mismatches():
    # The ledger recorded one sha; the artifact now hashes to another. STALE,
    # regardless of PASS vs HARD-STOP — the recorded verdict was over old bytes.
    header = {"artifact_sha256": "a" * 64}
    assert _is_stale(header, "b" * 64) is True


def test_not_stale_when_artifact_hash_matches():
    header = {"artifact_sha256": "a" * 64}
    assert _is_stale(header, "a" * 64) is False


# --- end-to-end main() tests: exercise the code-in-(0,1) staleness path-gating
# that was the actual bug (staleness skipped on the HARD-STOP path). _is_stale in
# isolation cannot catch a regression here; these drive main() over real files.

def _run_main(ledger_text, artifact_bytes):
    """Write artifact + ledger to temp files, run main(), return its exit code."""
    with tempfile.TemporaryDirectory() as d:
        art = Path(d) / "draft.md"
        art.write_bytes(artifact_bytes)
        led = Path(d) / "ledger.md"
        led.write_text(ledger_text.replace("{ARTIFACT}", str(art)), encoding="utf-8")
        argv = sys.argv
        sys.argv = ["check_validate.py", "ledger", str(led)]
        try:
            return main()
        finally:
            sys.argv = argv


def _ledger(status, sha, claim_block):
    return (f"artifact: {{ARTIFACT}}\nartifact_sha256: {sha}\ndate: 2026-06-13\n"
            f"mode: verify\ncorpus_scope: public+research\ndestination: internal\n"
            f"gate_f_run: n/a\nstatus: {status}\n\n" + claim_block)


_OPEN_CLAIM = block("C1", verdict="UNRESOLVED", passage="none", scope_match="n/a",
                    regrounded="n/a", disposition="queue")


def test_main_stale_hard_stop_is_caught():
    # THE REGRESSION: a HARD-STOP ledger whose artifact changed after it was written
    # must exit 2 (STALE), not 1. Before the fix this passed silently as exit 1.
    art = b"original bytes\n"
    sha = hashlib.sha256(art).hexdigest()
    code = _run_main(_ledger("HARD-STOP", sha, _OPEN_CLAIM), b"EDITED bytes\n")
    assert code == 2, code


def test_main_fresh_hard_stop_still_exits_1():
    # A HARD-STOP whose artifact is unchanged must still report open claims (exit 1),
    # not be swallowed by the new staleness branch.
    art = b"original bytes\n"
    sha = hashlib.sha256(art).hexdigest()
    code = _run_main(_ledger("HARD-STOP", sha, _OPEN_CLAIM), art)
    assert code == 1, code


def test_main_uppercase_sha_not_falsely_stale():
    # A byte-equal but uppercased recorded hash must NOT read as stale (fix 4).
    art = b"original bytes\n"
    sha = hashlib.sha256(art).hexdigest().upper()
    code = _run_main(_ledger("HARD-STOP", sha, _OPEN_CLAIM), art)
    assert code == 1, code


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"{len(fns)} tests passed")

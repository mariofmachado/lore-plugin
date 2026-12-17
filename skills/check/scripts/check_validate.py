#!/usr/bin/env python3
"""Fail-closed validator for lore:check claims ledgers.

Usage: check_validate.py ledger <path>
Exit codes: 0 = publishable (every claim RESOLVED, status PASS, artifact hash matches)
            1 = valid ledger with open claims (HARD STOP: the artifact may not ship)
            2 = malformed or stale ledger (structure / enum / consistency / hash errors)
"""
import hashlib
import re
import sys

VERDICTS = {"RESOLVED", "SCOPE-MISMATCH", "DISPUTED", "ATTRIBUTED-ONLY",
            "UNRESOLVED", "DROPPED"}
CLASSES = {"QUANT", "ATTRIBUTED", "MECHANISM", "INFERENCE"}
DISPOSITIONS = {"ingest-now", "queue", "escalate", "drop", "n/a"}
STATUSES = {"OPEN", "PASS", "HARD-STOP"}
HEADER_FIELDS = ("artifact", "date", "mode", "corpus_scope", "status",
                 "artifact_sha256", "destination", "gate_f_run")
DESTINATIONS = {"outward", "internal"}
PUBLISHABLE = {"RESOLVED"}
RESOLVED_REQUIRED = ("passage", "scope_match", "regrounded")
# SCOPE-MISMATCH / DISPUTED are artifact defects: queueing an ingest cannot fix them.
DEFECT_DISPOSITIONS = {"drop", "escalate"}
EMPTYISH = (None, "", "none", "n/a")


def _fields(block):
    """Parse `key: value` lines. Returns (fields, dup_keys). A duplicate key is a
    fail-closed signal, not a last-wins merge: an open claim must never be laundered
    to RESOLVED by appending a second `verdict:` line."""
    out, dups = {}, []
    for line in block.splitlines():
        m = re.match(r"^([a-z0-9_]+):\s*(.*)$", line)
        if m:
            k = m.group(1)
            if k in out:
                dups.append(k)
            out[k] = m.group(2).strip()
    return out, dups


def _is_stale(header, actual_sha):
    """True when the artifact's current sha differs from the one the ledger
    recorded. A stale ledger is just as misleading on a HARD-STOP as on a PASS:
    the recorded verdicts were reached over bytes that have since changed.
    Compare case- and whitespace-insensitively: hexdigest() is lowercase, but a
    hand-written or re-formatted ledger may carry an uppercased or padded hash that
    is byte-equal to the artifact and must NOT read as stale."""
    return actual_sha.strip().lower() != header["artifact_sha256"].strip().lower()


def validate(text):
    """Returns (exit_code, [messages])."""
    errors, open_items = [], []
    # A line shaped like a claim heading ("## C...") that is NOT a clean split point
    # ("## C<digits>") would be swallowed into the prior claim's body, where a
    # trailing verdict line could override an open verdict. Reject any such line.
    for line in text.splitlines():
        if re.match(r"^##\s*C", line) and not re.match(r"^## C\d+\s*$", line):
            errors.append(f"malformed claim heading: {line.strip()!r} "
                          "(expected exactly '## C<n>')")
    parts = re.split(r"^## (C\d+)\s*$", text, flags=re.M)
    header, header_dups = _fields(parts[0])
    if header_dups:
        errors.append(f"header: duplicate field(s) {sorted(set(header_dups))}")
    for f in HEADER_FIELDS:
        if not header.get(f):
            errors.append(f"header: missing field '{f}'")
    if header.get("status") and header["status"] not in STATUSES:
        errors.append(f"header: status '{header['status']}' not in {sorted(STATUSES)}")
    if header.get("destination") and header["destination"] not in DESTINATIONS:
        errors.append(f"header: destination '{header['destination']}' not in {sorted(DESTINATIONS)}")
    if header.get("destination") == "outward" and header.get("gate_f_run") != "yes":
        errors.append("header: destination is outward but gate_f_run is not 'yes' — "
                      "Gate F (IP + house style) must run before an outward artifact validates")
    claims = list(zip(parts[1::2], parts[2::2]))
    if not claims:
        errors.append("no claim blocks found (expected '## C1' ...)")
    for cid, block in claims:
        f, dups = _fields(block)
        if dups:
            errors.append(f"{cid}: duplicate field(s) {sorted(set(dups))} "
                          "(a repeated key cannot override an earlier value)")
        if not f.get("claim"):
            errors.append(f"{cid}: missing 'claim'")
        if f.get("class") not in CLASSES:
            errors.append(f"{cid}: class '{f.get('class')}' not in {sorted(CLASSES)}")
        verdict = f.get("verdict")
        if verdict not in VERDICTS:
            errors.append(f"{cid}: verdict '{verdict}' not in {sorted(VERDICTS)}")
            continue
        if verdict == "RESOLVED":
            for req in RESOLVED_REQUIRED:
                if f.get(req) in EMPTYISH:
                    errors.append(f"{cid}: RESOLVED requires non-empty '{req}'")
        elif verdict != "DROPPED":
            disp = f.get("disposition")
            if disp in EMPTYISH:
                errors.append(f"{cid}: verdict {verdict} requires a disposition "
                              "(ingest-now | queue | escalate | drop)")
            elif disp not in DISPOSITIONS:
                errors.append(f"{cid}: disposition '{disp}' not in {sorted(DISPOSITIONS)}")
            elif (verdict in ("SCOPE-MISMATCH", "DISPUTED")
                  and disp not in DEFECT_DISPOSITIONS):
                errors.append(f"{cid}: {verdict} is an artifact defect — disposition "
                              f"must be drop or escalate, not '{disp}'")
        if verdict in VERDICTS and verdict not in PUBLISHABLE:
            note = (" (drop recorded — re-verify the edited artifact for the final PASS)"
                    if verdict == "DROPPED" else "")
            open_items.append(f"{cid}: {verdict}{note} — {f.get('claim', '')[:80]}")
    if errors:
        return 2, errors
    publishable = not open_items
    status = header["status"]
    if publishable and status != "PASS":
        return 2, [f"all claims publishable but status is '{status}' — set status: PASS"]
    if not publishable and status == "PASS":
        return 2, [f"status says PASS but {len(open_items)} claim(s) are open"] + open_items
    if publishable:
        return 0, [f"PASS — {len(claims)} claim(s), all RESOLVED"]
    return 1, [f"HARD STOP — {len(open_items)} open claim(s):"] + open_items


def main():
    if len(sys.argv) != 3 or sys.argv[1] != "ledger":
        print("usage: check_validate.py ledger <path>", file=sys.stderr)
        return 2
    try:
        with open(sys.argv[2], encoding="utf-8") as fh:
            text = fh.read()
    except OSError as e:
        print(f"cannot read ledger: {e}", file=sys.stderr)
        return 2
    code, messages = validate(text)
    if code in (0, 1):
        # Staleness guard: a ledger's verdicts are only valid for the exact artifact
        # bytes they verified. This holds for a HARD-STOP as much as a PASS — a
        # HARD-STOP ledger written against since-edited text is just as misleading.
        # Recompute and compare on both paths; only a malformed ledger (code 2, where
        # the header may be unreadable) skips it.
        header, _ = _fields(re.split(r"^## (C\d+)\s*$", text, flags=re.M)[0])
        try:
            with open(header["artifact"], "rb") as fh:
                actual = hashlib.sha256(fh.read()).hexdigest()
        except OSError as e:
            print(f"cannot read artifact for the staleness check: {e}", file=sys.stderr)
            return 2
        if _is_stale(header, actual):
            label = "STALE PASS" if code == 0 else "STALE HARD-STOP"
            print(f"{label} — the artifact changed after this ledger was written; "
                  "re-run VERIFY (delta re-verify applies)")
            return 2
    for m in messages:
        print(m)
    return code


if __name__ == "__main__":
    sys.exit(main())

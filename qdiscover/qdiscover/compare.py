"""Compare a program's result rows between clean and target installations.

Alarms (correctness verdicts, each needs the clean side to pass):

- ``crash``: clean ran, target raised or died
- ``hang``: clean ran, target made no progress
- ``semantic``: at an aligned call, clean's semantic check passed and target's failed
- ``reuse``: at an aligned call, clean's reuse check passed and target's failed
- ``params``: at an aligned call, the parameter contract held on clean and failed on target
- ``assert``: a developer assertion (kept as a soft assertion) passed on clean and failed or raised on target

Exposure (not a verdict): the call sequence or an aligned call's output fingerprint differs.

A program is stable when two clean runs agree on status, call sequence, output fingerprints and check verdicts.
Only stable programs, and only stable calls, can raise alarms or exposure.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def _digest(fp: Any) -> str | None:
    """A digest of a fingerprint JSON (or list of them). None when any part failed."""
    if fp is None:
        return "none"
    fps = fp if isinstance(fp, list) else [fp]
    if any(f.get("failed") for f in fps):
        return None
    return hashlib.sha256(json.dumps([f["parts"] for f in fps], sort_keys=True).encode()).hexdigest()[:16]


def call_key(c: dict) -> tuple:
    return (c.get("entry"), c.get("object"))


def call_sig(c: dict) -> tuple:
    checks = c.get("checks") or {}
    return (call_key(c), c.get("error"), _digest(c.get("output")),
            tuple(sorted((k, v[0]) for k, v in checks.items())))


def row_sig(r: dict) -> tuple:
    return (r.get("status"), r.get("exc_type"), tuple(call_sig(c) for c in r.get("calls", [])),
            tuple(map(tuple, r.get("asserts", []))))


def stable_asserts(a: dict, b: dict) -> list[bool]:
    xa, xb = a.get("asserts", []), b.get("asserts", [])
    return [i < len(xb) and list(xa[i]) == list(xb[i]) for i in range(len(xa))]


def stable_calls(a: dict, b: dict) -> list[bool] | None:
    """Per-call stability between two clean runs, or None when the program as a whole is unstable."""
    if a.get("status") != b.get("status") or a.get("exc_type") != b.get("exc_type"):
        return None
    ca, cb = a.get("calls", []), b.get("calls", [])
    if [call_key(c) for c in ca] != [call_key(c) for c in cb]:
        return None
    calls = [call_sig(x) == call_sig(y) and _digest(x.get("output")) is not None for x, y in zip(ca, cb)]
    return calls + [{"asserts": stable_asserts(a, b)}]


def compare_row(clean: dict, target: dict, stable: list[bool] | None) -> dict:
    """Alarms and exposure of one program."""
    out: dict = {"alarms": [], "exposed": False}
    if stable is None or clean.get("status") != "ok":
        out["skipped"] = "unstable or invalid on clean"
        return out
    ts = target.get("status")
    if ts in ("error", "died"):
        out["alarms"].append({"oracle": "crash", "status": ts, "exc_type": target.get("exc_type"),
                              "frame": target.get("frame"), "stage": target.get("stage"),
                              "message": (target.get("message") or "")[:200]})
        out["exposed"] = True
        return out
    if ts == "hang":
        out["alarms"].append({"oracle": "hang"})
        out["exposed"] = True
        return out
    if stable and isinstance(stable[-1], dict):
        sa = stable[-1]["asserts"]
        stable = stable[:-1]
    else:
        sa = []
    ca_, ta_ = clean.get("asserts", []), target.get("asserts", [])
    for i, (x, y) in enumerate(zip(ca_, ta_)):
        if i < len(sa) and sa[i] and x[1] == "pass" and y[1] in ("fail", "error") and x[0] == y[0]:
            out["alarms"].append({"oracle": "assert", "index": i, "kind": x[0], "target": y[1]})
            out["exposed"] = True
    cc, tc = clean.get("calls", []), target.get("calls", [])
    if [call_key(c) for c in cc] != [call_key(c) for c in tc]:
        out["exposed"] = True
        out["exposure"] = "call sequence differs"
    for i, (c, t) in enumerate(zip(cc, tc)):
        if not stable[i] or call_key(c) != call_key(t):
            continue
        if t.get("error") and not c.get("error"):
            out["alarms"].append({"oracle": "crash", "status": "call error", "exc_type": t["error"], "call": i})
            out["exposed"] = True
            continue
        dt = _digest(t.get("output"))
        if dt is not None and dt != _digest(c.get("output")):
            out["exposed"] = True
        ck, tk = c.get("checks") or {}, t.get("checks") or {}
        for name in ("semantic", "reuse", "params"):
            if name in ck and name in tk and ck[name][0] == "pass" and tk[name][0] == "fail":
                out["alarms"].append({"oracle": name, "call": i, "entry": c.get("entry"),
                                      "object": c.get("object"), "reason": tk[name][1]})
    return out

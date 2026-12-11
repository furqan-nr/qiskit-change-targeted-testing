#!/usr/bin/env python3
"""Oracle-power diagnostic on development faults (never on held-out faults).

For each fault, the test functions added by its fix are extracted from the fix commit exactly as seeds are
(assertions removed), and run on clean Qiskit and on the fault overlay with the in-run oracles. A fault is
"caught without assertions" when one of these programs raises an alarm. This bounds what an assertion-free
generator can detect even when it produces the developer's own trigger. The programs are diagnostic only and
never enter a corpus.

    oracle_power.py --base-venv <clean venv> --qiskit <clone> --faults id=commit ... --work <dir> --out out.json
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from leakage_audit import fix_tests  # noqa: E402
from qdiscover.compare import compare_row, stable_calls  # noqa: E402
from qdiscover.execute import run_batch  # noqa: E402
from qdiscover.overlay import fix_patch, make_overlay, python_of  # noqa: E402
from qdiscover.seeds import extract_source  # noqa: E402

CHECKS = ("semantic", "reuse", "params")
SOFT = "--soft-asserts" in sys.argv
if SOFT:
    sys.argv.remove("--soft-asserts")


def fix_programs(repo: str, commit: str) -> tuple[list[dict], dict]:
    files, added, modified = fix_tests(repo, commit)
    wanted = {(p, n) for d in (added, modified) for p, ns in d.items() for n in ns}
    progs, drops = [], {}
    for path in sorted({p for p, _ in wanted}):
        src = subprocess.run(["git", "-C", repo, "show", f"{commit}:{path}"], capture_output=True, text=True).stdout
        seeds, d = extract_source(src, path, soft_asserts=SOFT)
        for k, v in d.items():
            drops[k] = drops.get(k, 0) + v
        for s in seeds:
            if (path, s.test_name) in wanted:
                progs.append({"name": s.id, "code": s.code})
    return progs, {"fix_tests": len(wanted), "extracted": len(progs), "drops_in_files": drops}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-venv", required=True)
    ap.add_argument("--qiskit", required=True)
    ap.add_argument("--faults", nargs="+", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    clean_py = python_of(a.base_venv)
    out = []
    for pair in a.faults:
        fid, commit = pair.split("=", 1)
        progs, info = fix_programs(a.qiskit, commit)
        row = {"fault": fid, **info}
        if progs:
            c1, _ = run_batch(progs, python=clean_py, checks=CHECKS)
            c2, _ = run_batch(progs, python=clean_py, checks=CHECKS)
            ov = Path(a.work) / f"op_{fid}"
            make_overlay(a.base_venv, ov, patch=fix_patch(a.qiskit, commit))
            t, _ = run_batch(progs, python=python_of(ov), checks=CHECKS)
            shutil.rmtree(ov, ignore_errors=True)
            row["valid_on_clean"] = sum(r["status"] == "ok" for r in c1)
            per = {}
            for p, r1, r2, rt in zip(progs, c1, c2, t):
                cmp = compare_row(r1, rt, stable_calls(r1, r2))
                if cmp["alarms"] or cmp["exposed"]:
                    per[p["name"].rsplit("::", 1)[-1]] = {"alarms": [x["oracle"] for x in cmp["alarms"]],
                                                          "exposed": cmp["exposed"]}
            row["programs"] = per
            row["caught"] = any(v["alarms"] for v in per.values())
            row["exposed"] = any(v["exposed"] for v in per.values())
        out.append(row)
        print(fid, row.get("extracted"), "valid", row.get("valid_on_clean"), "caught", row.get("caught"),
              "exposed", row.get("exposed"), flush=True)
    Path(a.out).write_text(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

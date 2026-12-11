#!/usr/bin/env python3
"""Fault-blind feasibility count for a fresh held-out pool.

Applies the R3/R4/R5 mining rule, steps 1 to 4 (selection/mine_pools.py in furqan-nr/06_r4_repo, imported, not
copied) to commit ranges, excludes every R3, R4, R5 and contacted fault, and prints counts only. It reads commit
metadata and file paths. It never prints or stores a subject, an id, a patch or a test. Revertibility (step 5)
needs base trees and is not applied here, so the counts are upper bounds.

    python tools/feasibility_counts.py --qiskit <clone> --r4-repo <06_r4_repo> --ranges 5f9bf19d4..origin/main
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--qiskit", required=True)
    ap.add_argument("--r4-repo", required=True)
    ap.add_argument("--ranges", nargs="+", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    sys.path.insert(0, str(Path(a.r4_repo) / "selection"))
    import mine_pools as M  # noqa: E402
    r4 = json.loads((Path(a.r4_repo) / "selection" / "pools.json").read_text())["pools"]
    r5 = json.loads((Path(a.r4_repo) / "data" / "pools_r5.json").read_text())
    used = ({c["id"] for v in r4.values() for c in v} | {c["id"] for v in r5.values() for c in v["faults"]}
            | M.CONTACTED | M.R3_FAULTS)
    res = {}
    for rng in a.ranges:
        log = subprocess.run(["git", "-C", a.qiskit, "log", "--format=@@%h|%s", "--name-only", rng],
                             capture_output=True, text=True).stdout
        n = rust = tests = 0
        for blk in log.split("@@")[1:]:
            lines = blk.strip().split("\n")
            _, subj = lines[0].split("|", 1)
            files = lines[1:]
            if not any(x.startswith("releasenotes/notes/") for x in files):
                continue
            if not re.search(r"fix|bug|incorrect|wrong", subj, re.I):
                continue
            if not any((x.startswith("qiskit/") and x.endswith(".py")) or x.startswith("crates/") for x in files):
                continue
            if not M.compilation_related([x for x in files if x.startswith(("qiskit/", "crates/"))]):
                continue
            pr = (re.findall(r"#(\d+)\)?$", subj) or [""])[-1]
            if pr in used:
                continue
            n += 1
            rust += any(x.startswith("crates/") for x in files)
            tests += any(x.startswith("test/") for x in files)
        res[rng] = {"candidates_steps_1_to_4": n, "with_rust": rust, "fix_changes_tests": tests}
    print(json.dumps(res, indent=1))
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

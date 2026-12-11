#!/usr/bin/env python3
"""Validated detections, as the plan defines them (Section 4.3): an alarm on the fault, no alarm across a
20-run clean screen, and no alarm on the null control.

For every confirmed program of a pilot directory (``<fault>.confirmed.json`` from tools/confirm.py):

1. the program must not have raised any alarm on the null installation of the same arm
2. 20 clean runs, each in a fresh process, must all give the same result (status, call sequence, outputs, check
   and assertion verdicts)
3. 3 runs on the fault installation, each in a fresh process, must all raise an alarm with a confirmed oracle
   against the first clean run

A fault is validated when at least one of its confirmed programs passes all three. This tier was added after
the null control of the untuned check on 2.6.1 showed a clean-nondeterministic program that passed the two-run
screen and the confirmation step by chance.

    validate.py --base-venv <clean venv> --qiskit <clone> --out <pilot dir> --work <dir> [--clean-runs 20]
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from qdiscover.compare import compare_row, row_sig, stable_calls  # noqa: E402
from qdiscover.execute import run_batch  # noqa: E402
from qdiscover.overlay import fix_patch, make_overlay, python_of  # noqa: E402

CHECKS = ("semantic", "reuse", "params")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-venv", required=True)
    ap.add_argument("--qiskit", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--clean-runs", type=int, default=20)
    ap.add_argument("--fault-runs", type=int, default=3)
    a = ap.parse_args()
    out = Path(a.out)
    corpus = {json.loads(x)["name"]: json.loads(x) for x in (out / "corpus.jsonl").read_text().splitlines()}
    null_p = out / "faults" / "null.json"
    null_alarming = set(json.loads(null_p.read_text()).get("alarms", {})) if null_p.exists() else set()
    clean_py = python_of(a.base_venv)
    clean_cache: dict[str, tuple] = {}
    rows = []
    for cp in sorted((out / "faults").glob("*.confirmed.json")):
        conf = json.loads(cp.read_text())
        fid = conf["summary"]["fault"]
        if fid == "null" or not conf["confirmed"]:
            continue
        commit = json.loads((out / "faults" / f"{fid}.json").read_text())["commit"]
        ov = None
        progs = {}
        for name, oracles in conf["confirmed"].items():
            res = {"oracles": oracles}
            if name in null_alarming:
                res["validated"], res["why"] = False, "alarms on the null installation"
                progs[name] = res
                continue
            p = [{"name": name, "code": corpus[name]["code"]}]
            if name not in clean_cache:
                runs = [run_batch(p, python=clean_py, checks=CHECKS)[0][0] for _ in range(a.clean_runs)]
                clean_cache[name] = (runs[0], len({row_sig(r) for r in runs}) == 1)
            first, stable = clean_cache[name]
            if not stable:
                res["validated"], res["why"] = False, f"differs across {a.clean_runs} clean runs"
                progs[name] = res
                continue
            if ov is None:
                ov = Path(a.work) / f"va_{out.name}_{fid}"
                make_overlay(a.base_venv, ov, patch=fix_patch(a.qiskit, commit))
            hits = 0
            for _ in range(a.fault_runs):
                t = run_batch(p, python=python_of(ov), checks=CHECKS)[0][0]
                got = {al["oracle"] for al in compare_row(first, t, stable_calls(first, first))["alarms"]}
                hits += bool(got & set(oracles))
            res["validated"] = hits == a.fault_runs
            res["why"] = "" if res["validated"] else f"alarm in {hits} of {a.fault_runs} fault runs"
            progs[name] = res
        if ov is not None:
            shutil.rmtree(ov, ignore_errors=True)
        row = {"fault": fid, "validated": any(v["validated"] for v in progs.values()), "programs": progs}
        (out / "faults" / f"{fid}.validated.json").write_text(json.dumps(row, indent=1))
        rows.append(row)
        print(fid, "validated" if row["validated"] else "not validated",
              {n[:24]: v["why"] or "ok" for n, v in progs.items()}, flush=True)
    summary = {"confirmed_faults": len(rows), "validated_faults": sum(r["validated"] for r in rows),
               "validated": sorted(r["fault"] for r in rows if r["validated"]),
               "rejected": {r["fault"]: sorted({v["why"] for v in r["programs"].values()}) for r in rows
                            if not r["validated"]}}
    (out / "validated_summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

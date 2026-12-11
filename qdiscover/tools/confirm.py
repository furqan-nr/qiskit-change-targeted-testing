#!/usr/bin/env python3
"""Confirm pilot alarms in fresh processes and summarise detections (development faults only).

For every fault result of ``tools/pilot.py faults``, up to ``--per-signature`` alarming programs per alarm
signature are rerun, each in its own process: twice on clean Qiskit and once on the fault overlay. An alarm is
confirmed when the fault run raises an alarm with the same oracle and neither clean run differs from the other.
A fault is detected when at least one alarm is confirmed. The summary also gives detection without the assertion
oracle, by seeds alone, and by oracle.

    confirm.py --base-venv <clean venv> --qiskit <clone> --out <pilot dir> --work <dir>
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from qdiscover.compare import compare_row, stable_calls  # noqa: E402
from qdiscover.execute import run_batch  # noqa: E402
from qdiscover.overlay import fix_patch, make_overlay, python_of  # noqa: E402
from qdiscover.triage import signature  # noqa: E402

CHECKS = ("semantic", "reuse", "params")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-venv", required=True)
    ap.add_argument("--qiskit", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--per-signature", type=int, default=3)
    a = ap.parse_args()
    out = Path(a.out)
    corpus = {json.loads(x)["name"]: json.loads(x) for x in (out / "corpus.jsonl").read_text().splitlines()}
    clean_py = python_of(a.base_venv)
    summary = []
    for rp in sorted((out / "faults").glob("*.json")):
        if rp.name.endswith(".confirmed.json"):
            continue
        r = json.loads(rp.read_text())
        if r.get("error"):
            summary.append({"fault": r["fault"], "error": r["error"]})
            continue
        conf_p = out / "faults" / f"{r['fault']}.confirmed.json"
        if conf_p.exists():
            summary.append(json.loads(conf_p.read_text())["summary"])
            continue
        by_sig: dict[tuple, list[str]] = defaultdict(list)
        for name, alarms in r["alarms"].items():
            for al in alarms:
                sig = signature(al)
                if name not in by_sig[sig] and len(by_sig[sig]) < a.per_signature:
                    by_sig[sig].append(name)
        names = sorted({n for v in by_sig.values() for n in v})
        confirmed: dict[str, list[str]] = {}
        if names:
            ov = Path(a.work) / f"cf_{out.name}_{r['fault']}"
            make_overlay(a.base_venv, ov, patch=fix_patch(a.qiskit, r["commit"]) if r.get("commit") else None)
            for n in names:
                prog = [{"name": n, "code": corpus[n]["code"]}]
                c1 = run_batch(prog, python=clean_py, checks=CHECKS)[0][0]
                c2 = run_batch(prog, python=clean_py, checks=CHECKS)[0][0]
                t = run_batch(prog, python=python_of(ov), checks=CHECKS)[0][0]
                cmp = compare_row(c1, t, stable_calls(c1, c2))
                want = {al["oracle"] for al in r["alarms"][n]}
                got = sorted({al["oracle"] for al in cmp["alarms"]} & want)
                if got:
                    confirmed[n] = got
            shutil.rmtree(ov, ignore_errors=True)
        oracles = Counter(o for v in confirmed.values() for o in v)
        seeds_only = [n for n in confirmed if n.startswith("seed:")]
        non_assert = [n for n, v in confirmed.items() if set(v) - {"assert"}]
        s = {"fault": r["fault"], "alarming_programs": r["alarming_programs"], "rerun": len(names),
             "confirmed_programs": len(confirmed), "detected": bool(confirmed),
             "detected_without_assert_oracle": bool(non_assert), "detected_by_seeds_alone": bool(seeds_only),
             "oracles": dict(oracles), "exposed_programs": r["exposed_programs"],
             "cost_cpu_s": round(r["cost"]["cpu_s"], 1)}
        conf_p.write_text(json.dumps({"summary": s, "confirmed": confirmed, "signatures":
                                      {"|".join(map(str, k)): v for k, v in by_sig.items()}}, indent=1))
        summary.append(s)
        print(json.dumps(s), flush=True)
    faults = [s for s in summary if s.get("fault") != "null" and not s.get("error")]
    null = [s for s in summary if s.get("fault") == "null"]
    total = {"faults": len(faults), "detected": sum(s["detected"] for s in faults),
             "detected_without_assert_oracle": sum(s["detected_without_assert_oracle"] for s in faults),
             "detected_by_seeds_alone": sum(s["detected_by_seeds_alone"] for s in faults),
             "exposed": sum(s["exposed_programs"] > 0 for s in faults),
             "null_alarming_programs": null[0]["alarming_programs"] if null else None,
             "null_confirmed": null[0]["confirmed_programs"] if null else None,
             "errors": [s for s in summary if s.get("error")]}
    (out / "summary.json").write_text(json.dumps({"total": total, "faults": summary}, indent=1))
    print(json.dumps(total, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

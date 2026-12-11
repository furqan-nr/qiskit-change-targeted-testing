#!/usr/bin/env python3
"""Compare arms on the same faults: per-fault detections and a one-sided exact sign test on discordant faults.

Each arm is a pilot directory with ``summary.json`` (from tools/confirm.py). A fault is detected by an arm when
at least one of its alarms was confirmed in fresh processes. Development faults only. The test decides nothing
here: it shows the size of the difference the registered study would need.

    compare_arms.py --arm seeded=<dir> --arm random=<dir> [--out table.json]
"""
from __future__ import annotations

import argparse
import json
from math import comb
from pathlib import Path


def sign_test(wins: int, losses: int) -> float:
    """One-sided exact sign test: P(X >= wins) for X ~ Binomial(wins + losses, 1/2)."""
    n = wins + losses
    if n == 0:
        return 1.0
    return sum(comb(n, k) for k in range(wins, n + 1)) / 2 ** n


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arm", action="append", required=True, help="name=pilot directory")
    ap.add_argument("--out")
    a = ap.parse_args()
    arms = {}
    for spec in a.arm:
        name, d = spec.split("=", 1)
        s = json.loads((Path(d) / "summary.json").read_text())
        arms[name] = {r["fault"]: r for r in s["faults"] if r.get("fault") != "null"}
        arms[name]["_total"] = s["total"]
        cut = Path(d) / "cut.json"
        arms[name]["_cost"] = json.loads(cut.read_text())["clean_program_cpu_s"] if cut.exists() else None
    names = list(arms)
    faults = sorted(set.intersection(*[set(k for k in v if not k.startswith("_")) for v in arms.values()]))
    rows = []
    for f in faults:
        rows.append({"fault": f, **{n: bool(arms[n][f].get("detected")) for n in names}})
    res = {"faults": len(faults), "detected": {n: sum(r[n] for r in rows) for n in names},
           "null_alarms": {n: arms[n]["_total"].get("null_confirmed") for n in names},
           "clean_program_cpu_s": {n: arms[n]["_cost"] for n in names}, "pairs": {}}
    for i, x in enumerate(names):
        for y in names[i + 1:]:
            w = sum(r[x] and not r[y] for r in rows)
            l_ = sum(r[y] and not r[x] for r in rows)
            res["pairs"][f"{x}>{y}"] = {"only_" + x: w, "only_" + y: l_, "p_one_sided": round(sign_test(w, l_), 4)}
    res["per_fault"] = [r for r in rows if any(r[n] for n in names)]
    print(json.dumps(res, indent=1))
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

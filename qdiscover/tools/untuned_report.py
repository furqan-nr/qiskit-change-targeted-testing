#!/usr/bin/env python3
"""Report of the untuned development check (frozen configuration v0.3).

Reads, per base, the seeded arm ``u_<base>_seeded`` and the random arm ``u_<base>_randomcut`` from the work
directory. For each arm and tier (confirmed, validated) it gives the detected faults, and for the two arms the
discordant faults and the one-sided exact sign test, per base and pooled. Bases that have not finished are
listed as pending.

    untuned_report.py --work <dir> [--out report.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare_arms import sign_test  # noqa: E402

BASES = ["2.6.1", "2.3.1", "1.2.4", "2.1.2", "2.2.3", "1.1.2", "1.3.3", "2.0.3", "2.5.2", "2.4.2"]


def detected(d: Path, tier: str) -> set[str] | None:
    if tier == "confirmed":
        p = d / "summary.json"
        if not p.exists():
            return None
        return {r["fault"] for r in json.loads(p.read_text())["faults"] if r.get("detected") and r["fault"] != "null"}
    p = d / "validated_summary.json"
    if not p.exists():
        return None
    return set(json.loads(p.read_text())["validated"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    w = Path(a.work)
    faults = json.loads((w / "faults_rest.json").read_text())
    rep = {"bases": {}, "pooled": {}, "pending": []}
    pooled = {t: {"seeded": set(), "random": set(), "faults": 0} for t in ("confirmed", "validated")}
    for b in BASES:
        s, r = w / f"u_{b}_seeded", w / f"u_{b}_randomcut"
        row = {"faults": len(faults[b])}
        done = True
        for t in ("confirmed", "validated"):
            ds, dr = detected(s, t), detected(r, t)
            if ds is None or dr is None:
                done = False
                continue
            only_s, only_r = len(ds - dr), len(dr - ds)
            row[t] = {"seeded": sorted(ds), "random": sorted(dr), "only_seeded": only_s, "only_random": only_r,
                      "p_one_sided": round(sign_test(only_s, only_r), 4)}
            pooled[t]["seeded"] |= {f"{b}:{x}" for x in ds}
            pooled[t]["random"] |= {f"{b}:{x}" for x in dr}
            pooled[t]["faults"] += len(faults[b])
        cut = r / "cut.json"
        if cut.exists():
            row["clean_program_cpu_s"] = json.loads(cut.read_text())["clean_program_cpu_s"]
        null = s / "faults" / "null.json"
        if null.exists():
            row["null_alarming_programs_seeded"] = json.loads(null.read_text())["alarming_programs"]
        rep["bases"][b] = row
        if not done:
            rep["pending"].append(b)
    for t, v in pooled.items():
        os_, or_ = len(v["seeded"] - v["random"]), len(v["random"] - v["seeded"])
        rep["pooled"][t] = {"faults_finished": v["faults"], "seeded": len(v["seeded"]), "random": len(v["random"]),
                            "only_seeded": os_, "only_random": or_, "p_one_sided": round(sign_test(os_, or_), 4),
                            "seeded_faults": sorted(v["seeded"]), "random_faults": sorted(v["random"])}
    print(json.dumps(rep["pooled"], indent=1))
    print("pending:", rep["pending"])
    if a.out:
        Path(a.out).write_text(json.dumps(rep, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

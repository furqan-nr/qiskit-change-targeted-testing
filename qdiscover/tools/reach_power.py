#!/usr/bin/env python3
"""Reach-power diagnostic: does amplifying the developer tests of the changed module reach a fault?

For each development fault, the test files that the fix later changes are taken in their version from the fix's
parent commit, so the fix's own new tests are absent (99% of fixes put their test into a file that already
existed). Every test in those files becomes a seed (soft assertions, inlined fixtures, expanded parameters), and
each seed gets K mutants from the frozen generator. The programs run with the in-run oracles on clean Qiskit
(twice) and on the fault installation. Alarming programs are validated: an alarm on the fault in 3 of 3 fresh
runs, identical results in 20 fresh clean runs, and no alarm on a null installation.

Choosing the test file from the fix is fault-informed at the file level. The diagnostic therefore measures the
power of amplification given good targeting (in deployment the target comes from the changed code), in the same way
tools/oracle_power.py measures the oracles given the developer's trigger. Development faults only.

    reach_power.py --base-venv <clean venv> --qiskit <clone> --faults id=commit ... --work <dir> --out out.json
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from leakage_audit import fix_tests  # noqa: E402
from qdiscover.compare import compare_row, row_sig, stable_calls  # noqa: E402
from qdiscover.execute import run_batch  # noqa: E402
from qdiscover.generate import mutate  # noqa: E402
from qdiscover.overlay import fix_patch, make_overlay, python_of  # noqa: E402
from qdiscover.seeds import extract_source  # noqa: E402

CHECKS = ("semantic", "reuse", "params")


def module_programs(repo: str, commit: str, max_seeds: int, mutants: int) -> tuple[list[dict], dict]:
    files, _, _ = fix_tests(repo, commit)
    files = [f for f in files if f.startswith("test/python/") and f.endswith(".py")]
    seeds = []
    for path in files:
        r = subprocess.run(["git", "-C", repo, "show", f"{commit}^:{path}"], capture_output=True, text=True)
        if r.returncode != 0:
            continue
        s, _ = extract_source(r.stdout, path, soft_asserts=True, inline_fixtures=True, expand_params=True)
        seeds.extend(s)
    random.Random(f"reach|{commit}").shuffle(seeds)
    seeds = seeds[:max_seeds]
    progs = []
    for s in seeds:
        progs.append({"name": "seed:" + s.id, "code": s.code})
        for k in range(mutants):
            m = mutate(s.id, s.code, k)
            if m is not None:
                progs.append({"name": "mut:" + m.id, "code": m.code})
    seen, uniq = set(), []
    for p in progs:
        if p["name"] not in seen:
            seen.add(p["name"])
            uniq.append(p)
    return uniq, {"test_files": files, "seeds": len(seeds), "programs": len(uniq)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-venv", required=True)
    ap.add_argument("--qiskit", required=True)
    ap.add_argument("--faults", nargs="+", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-seeds", type=int, default=120)
    ap.add_argument("--mutants", type=int, default=4)
    ap.add_argument("--validate-max", type=int, default=3)
    a = ap.parse_args()
    clean_py = python_of(a.base_venv)
    out_p = Path(a.out)
    results = json.loads(out_p.read_text()) if out_p.exists() else {}
    null = Path(a.work) / "rp_null"
    if not null.exists():
        make_overlay(a.base_venv, null)
    for pair in a.faults:
        fid, commit = pair.split("=", 1)
        if fid in results:
            continue
        progs, info = module_programs(a.qiskit, commit, a.max_seeds, a.mutants)
        row = {"fault": fid, **info}
        if progs:
            ov = Path(a.work) / f"rp_{fid}"
            make_overlay(a.base_venv, ov, patch=fix_patch(a.qiskit, commit))
            c1, tot = run_batch(progs, python=clean_py, checks=CHECKS)
            c2, _ = run_batch(progs, python=clean_py, checks=CHECKS)
            t, _ = run_batch(progs, python=python_of(ov), checks=CHECKS)
            row["valid_on_clean"] = sum(r["status"] == "ok" for r in c1)
            row["clean_cpu_s"] = round(tot["cpu_s"], 1)
            alarming = []
            for p, r1, r2, rt in zip(progs, c1, c2, t):
                cmp = compare_row(r1, rt, stable_calls(r1, r2))
                if cmp["alarms"]:
                    alarming.append((p, sorted({x["oracle"] for x in cmp["alarms"]})))
            row["alarming_programs"] = len(alarming)
            validated = []
            for p, oracles in alarming[: a.validate_max * 4]:
                if len(validated) >= a.validate_max:
                    break
                pp = [p]
                cleans = [run_batch(pp, python=clean_py, checks=CHECKS)[0][0] for _ in range(20)]
                if len({row_sig(x) for x in cleans}) != 1:
                    continue
                first = cleans[0]
                n = run_batch(pp, python=python_of(null), checks=CHECKS)[0][0]
                if compare_row(first, n, stable_calls(first, first))["alarms"]:
                    continue
                hits = 0
                for _ in range(3):
                    x = run_batch(pp, python=python_of(ov), checks=CHECKS)[0][0]
                    got = {al["oracle"] for al in compare_row(first, x, stable_calls(first, first))["alarms"]}
                    hits += bool(got & set(oracles))
                if hits == 3:
                    validated.append({"program": p["name"], "oracles": oracles})
            row["validated"] = validated
            row["detected"] = bool(validated)
            row["detected_by_unmutated_seed"] = any(v["program"].startswith("seed:") for v in validated)
            shutil.rmtree(ov, ignore_errors=True)
        results[fid] = row
        out_p.write_text(json.dumps(results, indent=1))
        print(fid, "programs", row.get("programs"), "valid", row.get("valid_on_clean"), "alarming",
              row.get("alarming_programs"), "detected", row.get("detected"),
              [v["oracles"] for v in row.get("validated", [])], flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

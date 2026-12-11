#!/usr/bin/env python3
"""Minimise confirmed findings and export them as regression tests (development faults only).

For every detected fault in a pilot directory, the first confirmed program is minimised by delta debugging with
the predicate "alarm on the fault installation, and the clean run is unchanged from the recorded clean run".
The minimised program is exported as a pytest test that requires clean Qiskit's behaviour, and the test is run
on clean Qiskit (must pass) and on the fault installation (must fail).

    distil.py --base-venv <clean venv> --qiskit <clone> --out <pilot dir> --work <dir> --dest <tests dir>
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from qdiscover.compare import compare_row, stable_calls  # noqa: E402
from qdiscover.execute import PKG_ROOT, run_batch  # noqa: E402
from qdiscover.overlay import fix_patch, make_overlay, python_of  # noqa: E402
from qdiscover.triage import expected_from_clean, minimise, prune_unused, to_regression_test  # noqa: E402

CHECKS = ("semantic", "reuse", "params")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-venv", required=True)
    ap.add_argument("--qiskit", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--dest", required=True)
    ap.add_argument("--max-tests", type=int, default=60)
    a = ap.parse_args()
    out, dest = Path(a.out), Path(a.dest)
    dest.mkdir(parents=True, exist_ok=True)
    corpus = {json.loads(x)["name"]: json.loads(x) for x in (out / "corpus.jsonl").read_text().splitlines()}
    clean_py = python_of(a.base_venv)
    version = subprocess.run([clean_py, "-c", "import qiskit; print(qiskit.__version__)"],
                             capture_output=True, text=True).stdout.strip()
    report = []
    for cp in sorted((out / "faults").glob("*.confirmed.json")):
        conf = json.loads(cp.read_text())
        if not conf["confirmed"]:
            continue
        fid = conf["summary"]["fault"]
        r = json.loads((out / "faults" / f"{fid}.json").read_text())
        name = sorted(conf["confirmed"])[0]
        oracles = set(conf["confirmed"][name])
        ov = Path(a.work) / f"ds_{fid}"
        make_overlay(a.base_venv, ov, patch=fix_patch(a.qiskit, r["commit"]))

        def still_fails(src: str) -> bool:
            p = [{"name": "m", "code": src}]
            c1 = run_batch(p, python=clean_py, checks=CHECKS)[0][0]
            if c1["status"] != "ok":
                return False
            t = run_batch(p, python=python_of(ov), checks=CHECKS)[0][0]
            got = {al["oracle"] for al in compare_row(c1, t, stable_calls(c1, c1))["alarms"]}
            return bool(got & oracles)

        code = corpus[name]["code"]
        small, calls = minimise(code, still_fails, max_tests=a.max_tests)
        pruned = prune_unused(small)
        if still_fails(pruned):
            small = pruned
        clean_row = run_batch([{"name": "m", "code": small}], python=clean_py, checks=CHECKS)[0][0]
        test_src = to_regression_test(f"{fid}_{name.split(':')[0]}", small, expected_from_clean(clean_row),
                                      qiskit_version=version,
                                      note=f"Found on development fault {fid} by {', '.join(sorted(oracles))}.")
        tp = dest / f"test_found_{fid}.py"
        tp.write_text(test_src)
        env_args = ["-m", "pytest", "-q", "-p", "no:cacheprovider", str(tp)]
        import os
        env = {**os.environ, "PYTHONPATH": PKG_ROOT}
        on_clean = subprocess.run([clean_py, *env_args], capture_output=True, text=True, env=env).returncode == 0
        on_fault = subprocess.run([python_of(ov), *env_args], capture_output=True, text=True, env=env).returncode == 0
        shutil.rmtree(ov, ignore_errors=True)
        row = {"fault": fid, "program": name, "oracles": sorted(oracles), "lines_before": code.count("\n"),
               "lines_after": small.count("\n"), "predicate_calls": calls,
               "test_passes_on_clean": on_clean, "test_fails_on_fault": not on_fault, "test": tp.name}
        report.append(row)
        print(json.dumps(row), flush=True)
    (dest / "distil_report.json").write_text(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

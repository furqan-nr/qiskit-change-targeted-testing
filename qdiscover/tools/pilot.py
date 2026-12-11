#!/usr/bin/env python3
"""Development pilot on Python-only development faults (never on held-out faults).

    pilot.py corpus --python <clean venv python> --seeds seeds.jsonl --mutants 2 --out <dir>
    pilot.py faults --base-venv <clean venv> --qiskit <qiskit clone> --faults 13517 13833 ... --out <dir>
    pilot.py report --out <dir>

``corpus`` runs the compiler seeds and K mutants per seed on clean Qiskit twice, keeps programs that run, and
records which are stable. ``faults`` builds one overlay per fault (and a null overlay), runs the corpus on it,
and records alarms against the clean reference. Both steps resume from what is already on disk.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from qdiscover.compare import compare_row, stable_calls  # noqa: E402
from qdiscover.execute import run_batch  # noqa: E402
from qdiscover.generate import mutate, transplant  # noqa: E402
from qdiscover.overlay import fix_patch, make_overlay, python_of  # noqa: E402

CHECKS = ("semantic", "reuse", "params")


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def cmd_corpus(a) -> int:
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    seeds = [s for s in _jsonl(Path(a.seeds)) if s["compiler"]] if a.seeds else []
    progs = _jsonl(Path(a.programs)) if a.programs else []
    for s in seeds:
        progs.append({"name": "seed:" + s["id"], "code": s["code"], "seed": s["id"], "ops": []})
        for k in range(a.mutants):
            m = mutate(s["id"], s["code"], k)
            if m is not None:
                progs.append({"name": "mut:" + m.id, "code": m.code, "seed": s["id"], "ops": m.operators})
    if a.transplants:
        pool_dir = out / "pool"
        pool_dir.mkdir(exist_ok=True)
        rec_rows, rec_tot = run_batch([{"name": "seed:" + s["id"], "code": s["code"]} for s in seeds],
                                      python=a.python, timeout_s=a.timeout, record_inputs=str(pool_dir))
        pool = [(p.stem, p.read_bytes()) for p in sorted(pool_dir.glob("*.qpy"))]
        (out / "pool_cost.json").write_text(json.dumps({"circuits": len(pool), "cost": rec_tot}))
        for s in seeds:
            for k in range(a.transplants):
                m = transplant(s["id"], s["code"], pool, k)
                if m is not None:
                    progs.append({"name": "tx:" + m.id, "code": m.code, "seed": s["id"], "ops": m.operators})
    seen, uniq = set(), []
    for p in progs:
        if p["name"] not in seen:
            seen.add(p["name"])
            uniq.append(p)
    if a.limit:
        uniq = uniq[:a.limit]
    (out / "candidates.jsonl").write_text("\n".join(json.dumps(p) for p in uniq) + "\n")
    t0 = time.time()
    rows1, tot1 = run_batch([{"name": p["name"], "code": p["code"]} for p in uniq], python=a.python,
                            timeout_s=a.timeout, checks=CHECKS)
    valid = [p for p, r in zip(uniq, rows1) if r["status"] == "ok"]
    vrows1 = [r for r in rows1 if r["status"] == "ok"]
    rows2, tot2 = run_batch([{"name": p["name"], "code": p["code"]} for p in valid], python=a.python,
                            timeout_s=a.timeout, checks=CHECKS)
    stab = {}
    for p, r1, r2 in zip(valid, vrows1, rows2):
        stab[p["name"]] = stable_calls(r1, r2)
    (out / "corpus.jsonl").write_text("\n".join(json.dumps(p) for p in valid) + "\n")
    (out / "clean.jsonl").write_text("\n".join(json.dumps(r) for r in vrows1) + "\n")
    (out / "stability.json").write_text(json.dumps(stab))
    summary = {"candidates": len(uniq), "seeds": sum(p["name"].startswith("seed:") for p in uniq),
               "valid": len(valid), "valid_seeds": sum(p["name"].startswith("seed:") for p in valid),
               "stable": sum(v is not None for v in stab.values()),
               "invalid_reasons": Counter(r.get("exc_type") for r in rows1 if r["status"] != "ok").most_common(10),
               "clean_cost": {"run1": tot1, "run2": tot2}, "wall_s": round(time.time() - t0, 1)}
    (out / "corpus_summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    return 0


def cmd_faults(a) -> int:
    out = Path(a.out)
    corpus = _jsonl(out / "corpus.jsonl")
    clean = {r["name"]: r for r in _jsonl(out / "clean.jsonl")}
    stab = json.loads((out / "stability.json").read_text())
    progs = [{"name": p["name"], "code": p["code"]} for p in corpus]
    (out / "faults").mkdir(exist_ok=True)

    def one(fid):
        res_p = out / "faults" / f"{fid}.json"
        if res_p.exists():
            return
        ov = Path(a.work) / f"ov_{out.name}_{fid}"
        commit = a.commits.get(fid) if fid != "null" else None
        try:
            rec = make_overlay(a.base_venv, ov, patch=fix_patch(a.qiskit, commit) if commit else None)
        except Exception as exc:  # noqa: BLE001
            res_p.write_text(json.dumps({"fault": fid, "error": f"overlay: {exc}"}))
            return
        t0 = time.time()
        rows, tot = run_batch(progs, python=python_of(ov), timeout_s=a.timeout, checks=CHECKS)
        per = {}
        for r in rows:
            c = compare_row(clean[r["name"]], r, stab.get(r["name"]))
            if c["alarms"] or c["exposed"]:
                per[r["name"]] = c
        alarms = {n: c["alarms"] for n, c in per.items() if c["alarms"]}
        res = {"fault": fid, "commit": commit, "overlay": rec, "programs": len(rows), "cost": tot,
               "wall_s": round(time.time() - t0, 1), "alarming_programs": len(alarms),
               "exposed_programs": sum(c["exposed"] for c in per.values()),
               "exposed": sorted(per),
               "alarm_oracles": Counter(x["oracle"] for v in alarms.values() for x in v),
               "alarms": alarms}
        res_p.write_text(json.dumps(res, indent=1))
        print(fid, "alarming", len(alarms), "exposed", res["exposed_programs"], dict(res["alarm_oracles"]),
              f"{res['wall_s']} s", flush=True)
        shutil.rmtree(ov, ignore_errors=True)

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(a.jobs) as ex:
        list(ex.map(one, ["null"] + a.faults))
    return 0


def cmd_report(a) -> int:
    out = Path(a.out)
    rows = []
    for p in sorted((out / "faults").glob("*.json")):
        r = json.loads(p.read_text())
        rows.append({k: r.get(k) for k in ("fault", "alarming_programs", "exposed_programs", "alarm_oracles",
                                           "error")})
    print(json.dumps(rows, indent=1))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("corpus")
    c.add_argument("--python", required=True)
    c.add_argument("--seeds")
    c.add_argument("--programs", help="a ready program list (for example the random arm) instead of seeds")
    c.add_argument("--mutants", type=int, default=2)
    c.add_argument("--transplants", type=int, default=0, help="input transplants per seed (recorded on clean)")
    c.add_argument("--limit", type=int)
    c.add_argument("--timeout", type=float, default=60)
    c.add_argument("--out", required=True)
    f = sub.add_parser("faults")
    f.add_argument("--base-venv", required=True)
    f.add_argument("--qiskit", required=True)
    f.add_argument("--faults", nargs="+", required=True, help="id=commit pairs")
    f.add_argument("--work", required=True)
    f.add_argument("--timeout", type=float, default=60)
    f.add_argument("--jobs", type=int, default=2)
    f.add_argument("--out", required=True)
    r = sub.add_parser("report")
    r.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.cmd == "faults":
        pairs = [x.split("=", 1) for x in a.faults]
        a.commits = dict(pairs)
        a.faults = [p[0] for p in pairs]
    return {"corpus": cmd_corpus, "faults": cmd_faults, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())

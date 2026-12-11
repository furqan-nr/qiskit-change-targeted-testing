#!/usr/bin/env python3
"""Cut a screened corpus to an equal clean cost, in its frozen order.

Programs are kept in the order of ``corpus.jsonl`` until the cumulative clean program CPU time (first clean
run) reaches ``--cap`` seconds. The cap is normally the clean program CPU of the arm being compared with, so
both arms are run on the faults at the same measured clean cost.

    cut_corpus.py --src <pilot dir> --dst <new dir> --cap 159.5
    cut_corpus.py --src <pilot dir> --dst <new dir> --cap-from <other pilot dir>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def clean_cost(d: Path) -> float:
    """Clean program CPU of an arm, plus the cost of its transplant recording run when it had one."""
    cost = sum(r.get("program_cpu_s", 0.0) for r in _jsonl(d / "clean.jsonl"))
    pc = d / "pool_cost.json"
    if pc.exists():
        cost += json.loads(pc.read_text())["cost"]["cpu_s"]
    return cost


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--cap", type=float)
    g.add_argument("--cap-from")
    ap.add_argument("--shuffle-seed", type=int, help="take programs in a seeded random order, not file order")
    ap.add_argument("--exclude-prefix", action="append", default=[], help="drop programs whose name starts so")
    a = ap.parse_args()
    src, dst = Path(a.src), Path(a.dst)
    cap = a.cap if a.cap is not None else clean_cost(Path(a.cap_from))
    corpus = [p for p in _jsonl(src / "corpus.jsonl") if not p["name"].startswith(tuple(a.exclude_prefix))]
    if a.shuffle_seed is not None:
        import random
        random.Random(a.shuffle_seed).shuffle(corpus)
    clean = {r["name"]: r for r in _jsonl(src / "clean.jsonl")}
    stab = json.loads((src / "stability.json").read_text())
    kept, total = [], 0.0
    for p in corpus:
        c = clean[p["name"]].get("program_cpu_s", 0.0)
        if total + c > cap:
            if a.shuffle_seed is None:
                break          # frozen order (v0.3): stop at the first program that does not fit
            continue           # shuffled order: skip a program that does not fit, keep filling
        kept.append(p)
        total += c
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "corpus.jsonl").write_text("\n".join(json.dumps(p) for p in kept) + "\n")
    (dst / "clean.jsonl").write_text("\n".join(json.dumps(clean[p["name"]]) for p in kept) + "\n")
    (dst / "stability.json").write_text(json.dumps({p["name"]: stab[p["name"]] for p in kept}))
    info = {"source": str(src), "cap_s": round(cap, 2), "kept": len(kept), "of": len(corpus),
            "shuffle_seed": a.shuffle_seed, "excluded_prefixes": a.exclude_prefix,
            "clean_program_cpu_s": round(total, 2)}
    (dst / "cut.json").write_text(json.dumps(info, indent=1))
    print(json.dumps(info))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

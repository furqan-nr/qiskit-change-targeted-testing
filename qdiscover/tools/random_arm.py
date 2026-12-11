#!/usr/bin/env python3
"""Comparator arm: random generation with the same oracle portfolio.

Each program builds a circuit with Qiskit's ``random_circuit`` (seeded), optionally with parameters bound,
measurements or a transform, and compiles it with a random choice among the compiler entry points the seeds use:
``transpile`` with random options and coupling shape, a preset pass manager (run once or reused), or a random
standalone pass from ``qiskit.transpiler.passes`` that needs no constructor arguments. The programs run through
the same runner, in-run oracles and comparison as the seeded corpus, so a difference between the arms comes from
the programs, not from the oracles.

    random_arm.py --n 4000 --seed 20261106 --out random_programs.jsonl
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from qdiscover.generate import BASES, COMPILE_OPTIONS, PRELUDE, SHAPES, TRANSFORMS  # noqa: E402

TEMPLATE = '''
from qiskit.circuit.random import random_circuit
from qiskit import transpile
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager
import qiskit.transpiler.passes as _P

qc = random_circuit({n}, {depth}, max_operands={ops}, measure={measure}, seed={seed})
{transform}
{compile}
'''


def program(i: int, rng: random.Random) -> dict:
    n = rng.randint(1, 7)
    depth = rng.randint(1, 8)
    ops = rng.randint(1, min(3, n))
    measure = rng.random() < 0.3
    transform = ""
    if rng.random() < 0.3 and not measure:
        transform = f"qc = qc.{rng.choice(TRANSFORMS)}"
    kind = rng.choice(["transpile", "pm", "pm_reuse", "pass"])
    shape, basis = rng.choice(SHAPES), rng.choice(BASES)
    lvl = rng.randrange(4)
    if kind == "transpile":
        opt = rng.choice(sorted(COMPILE_OPTIONS))
        comp = (f"transpile(qc, coupling_map=_qd_cmap(qc, '{shape}'), basis_gates={basis}, "
                f"optimization_level={lvl}, {opt}={rng.choice(COMPILE_OPTIONS[opt])})")
    elif kind in ("pm", "pm_reuse"):
        comp = (f"pm = generate_preset_pass_manager({lvl}, coupling_map=_qd_cmap(qc, '{shape}'), "
                f"basis_gates={basis}, seed_transpiler={rng.randrange(100)})\npm.run(qc)")
        if kind == "pm_reuse":
            comp += f"\npm.run(random_circuit({n}, {depth}, seed={rng.randrange(10**6)}))\npm.run(qc)"
    else:
        comp = ("import inspect\n"
                "names = sorted(n for n in dir(_P) if inspect.isclass(getattr(_P, n)))\n"
                f"import random as _r\n_rng = _r.Random({rng.randrange(10**6)})\n"
                "for _ in range(20):\n"
                "    cls = getattr(_P, _rng.choice(names))\n"
                "    try:\n"
                "        p = cls()\n"
                "        break\n"
                "    except Exception:\n"
                "        p = None\n"
                "if p is not None:\n"
                "    p(qc)")
    code = PRELUDE + TEMPLATE.format(n=n, depth=depth, ops=ops, measure=measure, seed=rng.randrange(10**6),
                                     transform=transform, compile=comp)
    return {"name": f"rnd:{i:05d}", "code": code, "seed": "random", "ops": [kind]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    progs = [program(i, rng) for i in range(a.n)]
    Path(a.out).write_text("\n".join(json.dumps(p) for p in progs) + "\n")
    print(len(progs), "programs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

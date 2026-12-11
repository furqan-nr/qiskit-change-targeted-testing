#!/usr/bin/env python3
"""Law-based property programs over the Qiskit API surface.

Each program checks algebraic laws that the API promises, as soft assertions, so a law that holds on clean Qiskit
and fails (or raises) on a target installation is an alarm of the assertion oracle. The law families were
designed from the eleven 2.6.1 development faults fixed before June 2026 and from the thesis's channels (exact
global phase, determinism). They do not use any fault fixed later.

- gate laws, for every gate the library can build with default arguments, and its controlled versions:
  inverse is an involution, a gate times its inverse is the identity (with phase), the definition implements the
  gate, control commutes with inverse, the controlled operator equals the textbook controlled block, power(2)
  is the square
- binding commutes with structural operations: repeat, power, inverse, control, decompose, reverse_ops, to_gate,
  compose, and the parameter set is preserved
- serialization round trip (QPY, every supported version) for circuits with tricky registers, names, layouts,
  parameters and control flow
- seed determinism of seeded library generators and of transpile
- exact operator preservation, including global phase, for operator-preserving optimisation passes

    laws.py --out laws.jsonl
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

HEAD = '''if '_qd_assert' not in globals():
    def _qd_assert(kind, thunk):
        args, kw = thunk()
        import unittest
        getattr(unittest.TestCase(), kind)(*args, **kw)
import math
import numpy as np
from qiskit import QuantumCircuit, QuantumRegister, ClassicalRegister
from qiskit.quantum_info import Operator


def _eq(a, b):
    return Operator(a) == Operator(b)
'''

GATE_LAWS = HEAD + '''
from qiskit.circuit.library import get_standard_gate_name_mapping
import qiskit.circuit.library as lib

def _build(name):
    std = get_standard_gate_name_mapping()
    if name in std:
        g = std[name]
        if g.params:
            g = type(g)(*[0.7 + 0.31 * i for i in range(len(g.params))])
        return g
    cls = getattr(lib, name)
    for args in ([], [0.7], [2], [0.7, 2], [2, 0.7], [[0, 1]], [0.7, 0.4, 2]):
        try:
            return cls(*args)
        except Exception:
            continue
    return None

g = _build(__NAME__)
if g is not None and 0 < g.num_qubits <= 3 and not getattr(g, "num_clbits", 0):
    _qd_assert("assertTrue", lambda: ((_eq(g.inverse().inverse(), g),), {}))
    _qd_assert("assertTrue", lambda: ((Operator(g).compose(Operator(g.inverse())) == Operator(np.eye(2 ** g.num_qubits)),), {}))
    if g.definition is not None:
        _qd_assert("assertTrue", lambda: ((_eq(g.definition, g),), {}))
    _qd_assert("assertTrue", lambda: ((_eq(g.power(2), Operator(g).compose(Operator(g))),), {}))
    for n in ((1, 2) if g.name != "permutation" else ()):
        if g.num_qubits + n > 5:
            continue
        for cs in (None, 0, 2 ** n - 1):
            def _c(n=n, cs=cs):
                return g.control(n, ctrl_state=cs)
            def _block(n=n, cs=cs):
                u = Operator(g).data
                k = 2 ** n
                s = (k - 1) if cs is None else cs
                dim = k * u.shape[0]
                m = np.eye(dim, dtype=complex)
                idx = [x for x in range(dim) if x % k == s]
                m[np.ix_(idx, idx)] = u
                return Operator(m)
            _qd_assert("assertTrue", lambda _c=_c, _block=_block: ((Operator(_c()) == _block(),), {}))
            _qd_assert("assertTrue", lambda _c=_c: ((_eq(_c().inverse().inverse(), _c()),), {}))
            _qd_assert("assertTrue", lambda _c=_c, n=n, cs=cs: ((_eq(_c().inverse(), g.inverse().control(n, ctrl_state=cs)),), {}))
            _qd_assert("assertTrue", lambda _c=_c: ((_c().definition is None or _eq(_c().definition, _c()),), {}))
'''

BIND_LAWS = HEAD + '''
from qiskit.circuit import Parameter, ParameterVector, Gate
from qiskit.circuit.library import PauliEvolutionGate
from qiskit.quantum_info import Pauli

t, s = Parameter("t"), Parameter("s")
v = ParameterVector("v", 2)
def _circ(kind):
    qc = QuantumCircuit(3, global_phase=t / 2 if kind % 2 else 0)
    qc.rz(t, 0)
    qc.rx(2 * t - s, 1)
    qc.cx(0, 2)
    if kind in (1, 3):
        qc.append(PauliEvolutionGate(Pauli("XZ"), time=t), [0, 1])
        qc.append(PauliEvolutionGate(Pauli("ZZ"), time=s / 2), [1, 2])
    if kind in (2, 3):
        sub = QuantumCircuit(2)
        sub.ry(v[0], 0)
        sub.crz(v[1] * t, 0, 1)
        qc.append(sub.to_gate(), [1, 2])
    else:
        qc.ry(v[0] + v[1], 2)
    return qc

OPS = {
    "repeat": lambda c: c.repeat(3),
    "power": lambda c: c.power(2),
    "inverse": lambda c: c.inverse(),
    "control": lambda c: c.control(1),
    "decompose": lambda c: c.decompose(),
    "reverse_ops": lambda c: c.reverse_ops(),
    "to_gate": lambda c: (lambda q: (q.append(c.to_gate(), range(c.num_qubits)), q)[1])(QuantumCircuit(c.num_qubits)),
    "compose": lambda c: c.compose(c),
    "copy": lambda c: c.copy(),
}
c = _circ(__KIND__)
f = OPS[__OP__]
vals = {p: 0.3 + 0.17 * i for i, p in enumerate(c.parameters)}
_qd_assert("assertEqual", lambda: ((set(f(c).parameters), set(c.parameters)), {}))
_qd_assert("assertTrue", lambda: ((_eq(f(c).assign_parameters(vals), f(c.assign_parameters(vals))),), {}))
_qd_assert("assertTrue", lambda: ((_eq(f(c).assign_parameters([vals[p] for p in f(c).parameters]), f(c.assign_parameters(vals))),), {}))
'''

QPY_LAWS = HEAD + '''
import io
from qiskit import qpy, transpile
from qiskit.circuit import AncillaRegister, Parameter, Qubit, Clbit
from qiskit.transpiler import CouplingMap

def _circ(kind):
    t = Parameter("t")
    if kind == 0:
        qc = QuantumCircuit(QuantumRegister(2, "qr"), QuantumRegister(2, "ancilla"), ClassicalRegister(2, "c"))
    elif kind == 1:
        qc = QuantumCircuit(QuantumRegister(2, "q"), AncillaRegister(1, "anc"), ClassicalRegister(1, "meas"))
    elif kind == 2:
        qc = QuantumCircuit([Qubit(), Qubit(), Qubit()], [Clbit()])
    elif kind == 3:
        qc = QuantumCircuit(QuantumRegister(3, "\\u00e9t\\u00e4t"), ClassicalRegister(1, "cr"))
    else:
        qc = QuantumCircuit(QuantumRegister(3, "a"), QuantumRegister(1, "a_1"), ClassicalRegister(1, "c"))
    qc.global_phase = t / 3
    qc.h(0)
    qc.rz(t * 2, 1)
    qc.cx(0, 2)
    qc.measure(0, 0)
    return qc

def _roundtrip(qc, version):
    with io.BytesIO() as f:
        qpy.dump(qc, f, version=version)
        f.seek(0)
        return qpy.load(f)[0]

qc = _circ(__KIND__)
lo = max(getattr(qpy, "QPY_COMPATIBILITY_VERSION", 10), 10)
for ver in range(lo, qpy.QPY_VERSION + 1):
    _qd_assert("assertEqual", lambda ver=ver: ((_roundtrip(qc, ver), qc), {}))
    if hasattr(qc, "ensure_physical"):
        def _phys(ver=ver):
            q = qc.copy()
            q.ensure_physical(q.num_qubits + 1)
            return (_roundtrip(q, ver), q)
        _qd_assert("assertEqual", lambda _phys=_phys: (_phys(), {}))
    def _transpiled(ver=ver):
        q = transpile(qc.assign_parameters({p: 0.4 for p in qc.parameters}), coupling_map=CouplingMap.from_line(qc.num_qubits + 2),
                      basis_gates=["cx", "rz", "sx", "x", "measure"], seed_transpiler=3, optimization_level=1)
        r = _roundtrip(q, ver)
        same = r == q and (r.layout is None) == (q.layout is None)
        if same and q.layout is not None:
            same = (r.layout.initial_index_layout() == q.layout.initial_index_layout()
                    and r.layout.final_index_layout() == q.layout.final_index_layout())
        return (same,)
    _qd_assert("assertTrue", lambda _transpiled=_transpiled: (_transpiled(), {}))
'''

SEED_LAWS = HEAD + '''
from qiskit import transpile
from qiskit.circuit.random import random_circuit
import qiskit.circuit.library as lib
import qiskit.quantum_info as qi

def _same(fn):
    a, b = fn(), fn()
    return a == b if not isinstance(a, np.ndarray) else np.array_equal(a, b)

FN = {
    "random_circuit_int": lambda: random_circuit(4, 5, seed=11),
    "random_circuit_gen": lambda: random_circuit(4, 5, seed=np.random.default_rng(11)),
    "quantum_volume_int": lambda: lib.quantum_volume(4, 4, seed=7) if hasattr(lib, "quantum_volume") else lib.QuantumVolume(4, 4, seed=7),
    "quantum_volume_gen": lambda: lib.quantum_volume(4, 4, seed=np.random.default_rng(7)) if hasattr(lib, "quantum_volume") else lib.QuantumVolume(4, 4, seed=np.random.default_rng(7)),
    "random_clifford": lambda: qi.random_clifford(3, seed=5),
    "random_clifford_gen": lambda: qi.random_clifford(3, seed=np.random.default_rng(5)),
    "random_unitary": lambda: qi.random_unitary(4, seed=5),
    "random_pauli": lambda: qi.random_pauli(4, seed=5),
    "random_statevector": lambda: qi.random_statevector(8, seed=5),
    "transpile_seed": lambda: transpile(random_circuit(5, 6, seed=3, measure=True), basis_gates=["cx", "rz", "sx", "x"],
                                        coupling_map=[[0, 1], [1, 2], [2, 3], [3, 4]], seed_transpiler=9, optimization_level=3),
}
_qd_assert("assertTrue", lambda: ((_same(FN[__NAME__]),), {}))
'''

PHASE_LAWS = HEAD + '''
from qiskit.circuit.library import CXGate, HGate, TGate, TdgGate, SGate, SdgGate
import qiskit.transpiler.passes as P

def _circ(kind):
    qc = QuantumCircuit(3, global_phase=[0.0, math.pi / 4, math.pi / 3, -1.1][kind % 4])
    if kind in (0, 1):
        qc.cx(0, 1); qc.cx(0, 1); qc.h(2); qc.h(2); qc.t(0); qc.tdg(0)
    elif kind == 2:
        qc.rx(-math.pi / 2, 0); qc.rx(-0.3, 0); qc.rz(-0.7, 1); qc.cx(0, 1); qc.rz(0.7, 1); qc.s(2); qc.sdg(2); qc.t(2)
    else:
        qc.h(0); qc.cx(0, 1); qc.t(1); qc.cx(0, 1); qc.tdg(1); qc.s(0); qc.cx(1, 2); qc.sdg(2); qc.x(2)
    return qc

PASSES = {
    "Optimize1qGatesDecomposition": lambda: P.Optimize1qGatesDecomposition(basis=["rz", "sx", "x"]),
    "CommutativeCancellation": lambda: P.CommutativeCancellation(),
    "InverseCancellation": lambda: P.InverseCancellation([CXGate(), HGate(), (TGate(), TdgGate()), (SGate(), SdgGate())]),
    "TemplateOptimization": lambda: P.TemplateOptimization(),
    "ConsolidateBlocks": lambda: P.ConsolidateBlocks(),
    "CommutativeInverseCancellation": lambda: P.CommutativeInverseCancellation(),
    "Optimize1qGatesSimpleCommutation": lambda: P.Optimize1qGatesSimpleCommutation(basis=["rz", "sx", "x"]),
    "UnitarySynthesis": lambda: P.UnitarySynthesis(basis_gates=["cx", "rz", "sx", "x"]),
    "OptimizeCliffordT": lambda: P.OptimizeCliffordT(),
    "OptimizeCliffords": lambda: P.OptimizeCliffords(),
    "RemoveIdentityEquivalent": lambda: P.RemoveIdentityEquivalent(),
    "HighLevelSynthesis": lambda: P.HighLevelSynthesis(),
}
qc = _circ(__KIND__)
p = PASSES[__NAME__]()
_qd_assert("assertTrue", lambda: ((Operator(p(qc)) == Operator(qc),), {}))
'''


def gate_names() -> list[str]:
    """Standard gate names plus library gate classes, resolved at run time inside each program."""
    std = ["h", "x", "y", "z", "s", "sdg", "t", "tdg", "sx", "sxdg", "rx", "ry", "rz", "p", "u", "u1", "u2", "u3",
           "r", "cx", "cy", "cz", "ch", "swap", "iswap", "ecr", "dcx", "csx", "cs", "csdg", "crx", "cry", "crz", "cp",
           "cu", "cu1", "cu3", "rxx", "ryy", "rzz", "rzx", "xx_minus_yy", "xx_plus_yy", "ccx", "cswap", "ccz", "rccx"]
    lib = ["MCPhaseGate", "MCU1Gate", "MCXGate", "MCXGrayCode", "MCXRecursive", "MCXVChain", "PermutationGate",
           "PauliGate", "DiagonalGate", "QFTGate", "RVGate", "GlobalPhaseGate", "MSGate"]
    return std + lib


def programs() -> list[dict]:
    out = []
    for g in gate_names():
        out.append({"name": f"law:gate:{g}", "code": GATE_LAWS.replace("__NAME__", repr(g))})
    for kind in range(4):
        for op in ["repeat", "power", "inverse", "control", "decompose", "reverse_ops", "to_gate", "compose", "copy"]:
            out.append({"name": f"law:bind:{kind}:{op}",
                        "code": BIND_LAWS.replace("__KIND__", str(kind)).replace("__OP__", repr(op))})
    for kind in range(5):
        out.append({"name": f"law:qpy:{kind}", "code": QPY_LAWS.replace("__KIND__", str(kind))})
    for nm in ["random_circuit_int", "random_circuit_gen", "quantum_volume_int", "quantum_volume_gen",
               "random_clifford", "random_clifford_gen", "random_unitary", "random_pauli", "random_statevector",
               "transpile_seed"]:
        out.append({"name": f"law:seed:{nm}", "code": SEED_LAWS.replace("__NAME__", repr(nm))})
    for nm in ["Optimize1qGatesDecomposition", "CommutativeCancellation", "InverseCancellation", "TemplateOptimization",
               "ConsolidateBlocks", "CommutativeInverseCancellation", "Optimize1qGatesSimpleCommutation",
               "UnitarySynthesis", "OptimizeCliffordT", "OptimizeCliffords", "RemoveIdentityEquivalent",
               "HighLevelSynthesis"]:
        for kind in range(4):
            out.append({"name": f"law:phase:{nm}:{kind}",
                        "code": PHASE_LAWS.replace("__KIND__", str(kind)).replace("__NAME__", repr(nm))})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    progs = programs()
    Path(a.out).write_text("\n".join(json.dumps({**p, "seed": "laws", "ops": []}) for p in progs) + "\n")
    print(len(progs), "law programs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

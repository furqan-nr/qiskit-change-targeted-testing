"""Metamorphic relations for compilation. Each relation takes a ``compile`` callable (circuit -> circuit) and
returns an OracleResult. A relation is used only where Qiskit's API promises it.

- ``mr_inverse_pair``: inserting U followed by its inverse does not change what the output implements
- ``mr_bind_order``: compiling then binding parameters implements the same operator as binding then compiling
- ``mr_pass_manager_reuse``: a pass manager run again on the same input, after another input, gives the same
  output (fixed seeds). Reuse bugs were among the developer-test triggers in R5
- ``mr_register_rename``: renaming registers does not change the compiled instructions or layout
"""
from __future__ import annotations

import random
from typing import Any, Callable, Mapping

from .fingerprint import compare, fingerprint
from .oracles import semantic_equivalence
from .verdict import OracleResult, failed, passed, unassessable

Compile = Callable[[Any], Any]


def mr_inverse_pair(circ: Any, compile: Compile, *, rng: random.Random | None = None, gate: Any = None,
                    max_qubits: int = 12) -> OracleResult:
    from qiskit.circuit.library import SXGate
    rng = rng or random.Random(0)
    gate = gate or SXGate()
    if circ.num_qubits < gate.num_qubits:
        return unassessable("mr_inverse_pair", "circuit too narrow")
    last = max((i for i, ins in enumerate(circ.data) if ins.operation.name not in ("measure", "barrier")),
               default=-1)
    k = rng.randint(0, last + 1)          # before the final measurements
    qs = rng.sample(range(circ.num_qubits), gate.num_qubits)
    follow = circ.copy_empty_like()
    for i, ins in enumerate(circ.data):
        if i == k:
            follow.append(gate, qs)
            follow.append(gate.inverse(), qs)
        follow.append(ins)
    if k == len(circ.data):
        follow.append(gate, qs)
        follow.append(gate.inverse(), qs)
    r = semantic_equivalence(circ, compile(follow), max_qubits=max_qubits)
    return _rename(r, "mr_inverse_pair", position=k, qubits=qs)


def mr_bind_order(circ: Any, values: Mapping, compile: Compile, *, max_qubits: int = 12) -> OracleResult:
    bound = circ.assign_parameters(values)
    late = compile(circ)
    try:
        late = late.assign_parameters({p: values[p] for p in late.parameters if p in values})
    except Exception as exc:  # noqa: BLE001
        return failed("mr_bind_order", f"binding the compiled circuit raised {type(exc).__name__}",
                      message=str(exc)[:200])
    r = semantic_equivalence(bound, late, max_qubits=max_qubits)
    return _rename(r, "mr_bind_order")


def mr_pass_manager_reuse(pm: Any, first: Any, other: Any) -> OracleResult:
    a = pm.run(first)
    pm.run(other)
    b = pm.run(first)
    r = compare(fingerprint(a), fingerprint(b))
    return _rename(r, "mr_pass_manager_reuse")


def mr_register_rename(circ: Any, compile: Compile) -> OracleResult:
    from qiskit import ClassicalRegister, QuantumCircuit, QuantumRegister
    if circ.num_vars if hasattr(circ, "num_vars") else False:
        return unassessable("mr_register_rename", "circuit has standalone variables")
    qr = [QuantumRegister(r.size, f"r{i}q") for i, r in enumerate(circ.qregs)]
    cr = [ClassicalRegister(r.size, f"r{i}c") for i, r in enumerate(circ.cregs)]
    if sum(r.size for r in qr) != circ.num_qubits or sum(r.size for r in cr) != circ.num_clbits:
        return unassessable("mr_register_rename", "circuit has bits outside registers")
    renamed = QuantumCircuit(*qr, *cr, global_phase=circ.global_phase)
    for ins in circ.data:
        if getattr(ins.operation, "blocks", None):
            return unassessable("mr_register_rename", "control flow is not renamed")
        renamed.append(ins.operation, [circ.find_bit(q).index for q in ins.qubits],
                       [circ.find_bit(c).index for c in ins.clbits])
    r = compare(fingerprint(compile(circ)), fingerprint(compile(renamed)), parts=("ops", "definitions", "layout"))
    return _rename(r, "mr_register_rename")


def _rename(r: OracleResult, name: str, **extra) -> OracleResult:
    return OracleResult(name, r.verdict, r.reason, {**r.detail, **extra})

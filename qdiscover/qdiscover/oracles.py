"""Oracle portfolio. Every oracle returns an OracleResult with verdict pass, fail or unassessable.

- ``crash_oracle`` and ``hang_oracle`` compare a program's outcome on clean and target Qiskit
- ``semantic_equivalence`` checks that a compiled circuit implements its input, accounting for initial layout,
  final permutation, ancillas and final measurements
- ``target_conformance`` checks contracts of a compiled circuit against a Target or coupling map
- ``fingerprint_oracle`` reports exposure (any representation change). It is not a correctness verdict
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

from .fingerprint import Fingerprint, compare
from .verdict import OracleResult, failed, passed, unassessable

DIRECTIVES = frozenset({"barrier", "snapshot", "delay"})
DYNAMIC = frozenset({"reset", "if_else", "while_loop", "for_loop", "switch_case", "break_loop",
                     "continue_loop", "store", "box"})


# ------------------------------------------------------------------------------------- outcomes

@dataclass
class Outcome:
    """What happened when a program ran in one Qiskit installation."""
    status: str                       # ok | error | hang | died
    exc_type: str | None = None
    message: str = ""
    frame: str | None = None          # innermost frame inside qiskit, "path:line:function"
    stage: str | None = None          # construction | transformation | other (from instrumentation)
    cpu_s: float = 0.0
    wall_s: float = 0.0
    outputs: dict[str, Any] = field(default_factory=dict)   # name -> Fingerprint JSON
    calls: list[dict] = field(default_factory=list)          # instrumented compiler calls

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def signature(self) -> tuple:
        return (self.status, self.exc_type, self.frame)


def crash_oracle(clean: Outcome, target: Outcome) -> OracleResult:
    if not clean.ok:
        return unassessable("crash", "program does not run on clean Qiskit", clean=clean.status)
    if target.status in ("error", "died"):
        return failed("crash", f"{target.status} on target", exc_type=target.exc_type, frame=target.frame,
                      stage=target.stage, message=target.message[:300])
    if target.status == "hang":
        return passed("crash", note="hang reported by the hang oracle")
    return passed("crash")


def hang_oracle(clean: Outcome, target: Outcome, budget_s: float) -> OracleResult:
    if not clean.ok:
        return unassessable("hang", "program does not run on clean Qiskit")
    if target.status == "hang":
        return failed("hang", f"no completion within {budget_s} s", clean_wall_s=clean.wall_s)
    return passed("hang")


def fingerprint_oracle(clean: Fingerprint | dict, target: Fingerprint | dict) -> OracleResult:
    a = clean if isinstance(clean, Fingerprint) else Fingerprint.from_json(clean)
    b = target if isinstance(target, Fingerprint) else Fingerprint.from_json(target)
    return compare(a, b)


# ------------------------------------------------------------------------------------- semantics

def _split_final_measurements(circ: Any):
    """Return (unitary part, [(qubit index, clbit index)], reason). reason is set when the circuit is
    dynamic or has non-final measurements."""
    data = list(circ.data)
    measured: set[int] = set()      # qubits whose final measurement has been seen (walking backwards)
    later: set[int] = set()         # qubits with an operation after (in time) the point reached
    tail: list[tuple[int, int]] = []
    body = []
    for ins in reversed(data):
        name = ins.operation.name
        qs = [circ.find_bit(q).index for q in ins.qubits]
        if name == "measure":
            q, c = qs[0], circ.find_bit(ins.clbits[0]).index
            if q in measured:
                return None, None, "repeated measurement"
            if q in later:
                return None, None, "measurement before the end of the circuit"
            tail.append((q, c))
            measured.add(q)
            continue
        if name == "barrier":
            continue
        later.update(qs)
        body.append(ins)
    for ins in body:
        name = ins.operation.name
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            cond = getattr(ins.operation, "condition", None)
        if name in DYNAMIC or cond is not None:
            return None, None, f"dynamic operation {name}"
        if ins.clbits:
            return None, None, f"classical arguments on {name}"
    unitary = circ.copy_empty_like()
    for ins in reversed(body):
        if ins.operation.name in DIRECTIVES:
            continue
        unitary.append(ins)
    return unitary, sorted(tail, key=lambda t: t[1]), None


def _layouts(compiled: Any, n: int):
    layout = getattr(compiled, "layout", None)
    if layout is None:
        if compiled.num_qubits != n:
            raise ValueError("compiled width differs and no layout is recorded")
        return list(range(n)), list(range(n))
    init = list(layout.initial_index_layout(filter_ancillas=True))
    final = list(layout.final_index_layout(filter_ancillas=True))
    if len(init) != n or len(final) != n:
        raise ValueError("layout length differs from the input width")
    return init, final


def semantic_equivalence(original: Any, compiled: Any, *, max_qubits: int = 12, atol: float = 1e-6) -> OracleResult:
    """Check that ``compiled`` implements ``original`` on the virtual qubits, with ancillas starting and ending
    in |0>, up to global phase. Final measurements must measure the same virtual qubit into the same clbit."""
    from qiskit.quantum_info import Operator
    name = "semantic"
    if original.parameters or compiled.parameters:
        return unassessable(name, "unbound parameters")
    u_orig, m_orig, why = _split_final_measurements(original)
    if why:
        return unassessable(name, f"input: {why}")
    u_comp, m_comp, why = _split_final_measurements(compiled)
    if why:
        return unassessable(name, f"output: {why}")
    n = original.num_qubits
    try:
        init, final = _layouts(compiled, n)
    except Exception as exc:  # noqa: BLE001
        return unassessable(name, f"layout: {exc}")
    # measurement map: virtual qubit -> clbit must be preserved
    want = {c: q for q, c in m_orig}
    got = {c: q for q, c in m_comp}
    if set(want) != set(got):
        return failed(name, "different set of measured clbits", input=sorted(want), output=sorted(got))
    for c, v in want.items():
        if got[c] != final[v]:
            return failed(name, "measurement reads the wrong qubit", clbit=c, expected_physical=final[v],
                          actual_physical=got[c])
    touched = set(init) | set(final)
    for ins in u_comp.data:
        touched.update(u_comp.find_bit(q).index for q in ins.qubits)
    active = sorted(touched)
    if len(active) > max_qubits:
        return unassessable(name, f"{len(active)} active qubits above the limit {max_qubits}")
    pos = {p: i for i, p in enumerate(active)}
    compact = type(u_comp)(len(active), global_phase=u_comp.global_phase)
    for ins in u_comp.data:
        compact.append(ins.operation, [pos[u_comp.find_bit(q).index] for q in ins.qubits])
    try:
        U = Operator(compact).data
        O = Operator(u_orig).data
    except Exception as exc:  # noqa: BLE001  opaque gates, unsupported operations
        return unassessable(name, f"operator: {type(exc).__name__}: {str(exc)[:120]}")
    dim = 2 ** n
    idx_in = np.zeros(dim, dtype=np.int64)
    idx_out = np.zeros(dim, dtype=np.int64)
    for x in range(dim):
        for v in range(n):
            if (x >> v) & 1:
                idx_in[x] |= 1 << pos[init[v]]
                idx_out[x] |= 1 << pos[final[v]]
    V = U[np.ix_(idx_out, idx_in)]
    k = np.unravel_index(np.argmax(np.abs(O)), O.shape)
    if abs(V[k]) < atol:
        return failed(name, "operator differs", max_abs_error=float(np.max(np.abs(V - O))))
    phase = V[k] / O[k]
    phase /= abs(phase)
    err = float(np.max(np.abs(V - phase * O)))
    if err > atol:
        return failed(name, "operator differs", max_abs_error=err, active_qubits=len(active))
    return passed(name, active_qubits=len(active), max_abs_error=err)


# ------------------------------------------------------------------------------------- contracts

def _walk(circ: Any, qmap: Sequence[int] | None = None):
    """Yield (operation, physical qubit tuple) through control-flow blocks."""
    for ins in circ.data:
        qs = tuple(circ.find_bit(q).index for q in ins.qubits)
        if qmap is not None:
            qs = tuple(qmap[i] for i in qs)
        yield ins.operation, qs
        for block in getattr(ins.operation, "blocks", ()) or ():
            inner = [qs[i] for i in range(len(block.qubits))]
            yield from _walk(block, inner)


def target_conformance(compiled: Any, *, target: Any = None, coupling_map: Any = None,
                       basis_gates: Sequence[str] | None = None, check_direction: bool = False) -> OracleResult:
    """Every operation must be supported on its qubits by the target, or lie on a coupling-map edge and in the
    basis. The recorded layout must be a valid permutation."""
    name = "conformance"
    viol: list[str] = []
    edges = None
    if coupling_map is not None:
        edges = set(map(tuple, coupling_map.get_edges()))
        if not check_direction:
            edges |= {(b, a) for a, b in edges}
    basis = set(basis_gates) if basis_gates is not None else None
    try:
        for op, qs in _walk(compiled):
            nm = op.name
            if nm in DIRECTIVES and nm != "delay":
                continue
            if target is not None:
                if not target.instruction_supported(nm, qs):
                    viol.append(f"{nm}{list(qs)} not supported by target")
            else:
                if basis is not None and nm not in basis and nm not in ("measure", "reset", "delay") \
                        and nm not in DYNAMIC:
                    viol.append(f"{nm} not in basis")
                if edges is not None and len(qs) == 2 and tuple(qs) not in edges:
                    viol.append(f"{nm}{list(qs)} not on a coupling edge")
                if edges is not None and len(qs) > 2 and nm not in DYNAMIC:
                    viol.append(f"{nm} acts on {len(qs)} qubits")
            if len(viol) >= 20:
                break
        layout = getattr(compiled, "layout", None)
        if layout is not None:
            init = list(layout.initial_index_layout())
            final = list(layout.final_index_layout())
            if len(set(init)) != len(init):
                viol.append("initial layout is not injective")
            if len(set(final)) != len(final):
                viol.append("final layout is not injective")
    except Exception as exc:  # noqa: BLE001
        return unassessable(name, f"{type(exc).__name__}: {str(exc)[:160]}")
    if viol:
        return failed(name, "contract violated", violations=viol)
    return passed(name)

"""Structured fingerprint of a circuit and, optionally, a pass property set.

The fingerprint is a set of named parts. Each part is a SHA-256 digest of a canonical encoding:

- ``header``: qubit and clbit counts, register names and sizes, standalone variables, global phase
- ``ops``: every instruction with its name, parameters, qubit indices, **clbit indices**, condition,
  control-flow blocks (recursively) and controlled-gate state
- ``definitions``: the definition of every non-standard operation, recursively. Two custom gates that share a
  name but not a definition therefore differ
- ``layout``: initial and final index layouts of the input qubits (ancillas excluded, see note below)
- ``ps:<key>``: one part per property-set key, when a property set is given

A part that cannot be encoded is recorded in ``failed`` with its exception. It is never replaced by a label,
so two failures can never compare equal (review finding F01). ``compare`` returns a three-valued verdict.

Ancilla entries of the initial layout are excluded because they vary between repeated fixed-seed runs in one
process on some releases, while instructions and input layouts do not.

Instruction labels are not part of the fingerprint. They are metadata and are not changed by compilation.
"""
from __future__ import annotations

import hashlib
import json
import math
import warnings
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

import numpy as np

ROUND = 10
MAX_DEPTH = 8
MAX_DEFINITION_OPS = 50_000
NO_DEFINITION = frozenset({"measure", "reset", "barrier", "delay", "store", "snapshot", "initialize",
                           "unitary", "isometry", "hamiltonian", "box", "if_else", "while_loop", "for_loop",
                           "switch_case", "break_loop", "continue_loop"})


class Unencodable(Exception):
    """A value has no canonical encoding."""


# ---------------------------------------------------------------------------------------------- values

def _num(x: complex | float) -> Any:
    if isinstance(x, complex) or (isinstance(x, np.complexfloating)):
        z = complex(x)
        if abs(z.imag) < 10 ** -ROUND:
            return round(z.real, ROUND) + 0.0
        return ["c", round(z.real, ROUND) + 0.0, round(z.imag, ROUND) + 0.0]
    v = float(x)
    if math.isnan(v):
        return "nan"
    if math.isinf(v):
        return "inf" if v > 0 else "-inf"
    return round(v, ROUND) + 0.0


def _array(a: np.ndarray) -> Any:
    a = np.asarray(a)
    if a.dtype.kind in "biu":
        return ["arr", list(a.shape), a.astype(np.int64).ravel().tolist()]
    if a.dtype.kind in "fc":
        r = np.round(a.real, ROUND) + 0.0
        i = np.round(np.imag(a), ROUND) + 0.0
        h = hashlib.sha256(r.tobytes() + b"|" + i.tobytes()).hexdigest()
        return ["arr", list(a.shape), h]
    raise Unencodable(f"array dtype {a.dtype}")


def _phase(gp: Any) -> Any:
    try:
        v = float(gp)
    except (TypeError, ValueError):
        return ["expr", str(gp)]
    return _num(v % (2 * math.pi)) if not math.isclose(v % (2 * math.pi), 2 * math.pi, abs_tol=1e-12) else 0.0


class _Ctx:
    def __init__(self) -> None:
        self.definitions: dict[str, Any] = {}
        self.definition_ops = 0
        self.definition_error: str | None = None
        self.standard = _standard_types()


def _standard_types() -> dict[str, type]:
    try:
        from qiskit.circuit.library import get_standard_gate_name_mapping
        return {k: type(v) for k, v in get_standard_gate_name_mapping().items()}
    except Exception:  # very old releases
        return {}


def _expr(node: Any, qmap: Mapping, cmap: Mapping) -> Any:
    """Classical expressions and legacy conditions, with bits replaced by indices."""
    from qiskit.circuit import Clbit, ClassicalRegister
    if node is None:
        return None
    if isinstance(node, Clbit):
        if node not in cmap:
            raise Unencodable("condition clbit outside circuit")
        return ["clbit", cmap[node]]
    if isinstance(node, ClassicalRegister):
        return ["creg", node.name, node.size]
    if isinstance(node, tuple):
        return ["tuple"] + [_expr(x, qmap, cmap) for x in node]
    if isinstance(node, (bool, int, np.integer)):
        return int(node)
    if isinstance(node, (float, np.floating)):
        return _num(node)
    cls = type(node).__name__
    out: list[Any] = [cls]
    if cls == "Var":
        var = node.var
        if isinstance(var, (Clbit, ClassicalRegister)):
            out.append(_expr(var, qmap, cmap))
        else:
            out.append(["standalone", getattr(node, "name", None)])
        out.append(str(node.type))
        return out
    for slot in ("op", "operand", "left", "right", "target", "index", "value", "type", "implicit"):
        if hasattr(node, slot):
            v = getattr(node, slot)
            if slot == "op" or slot == "type":
                out.append([slot, str(v)])
            else:
                out.append([slot, _expr(v, qmap, cmap)])
    if len(out) == 1:
        raise Unencodable(f"expression node {cls}")
    return out


def _param(p: Any, ins: Any, qmap: Mapping, cmap: Mapping, ctx: _Ctx, depth: int) -> Any:
    from qiskit.circuit import QuantumCircuit
    from qiskit.circuit.parameterexpression import ParameterExpression
    if isinstance(p, QuantumCircuit):
        bq = {b: qmap[q] for b, q in zip(p.qubits, ins.qubits)}
        bc = {b: cmap[c] for b, c in zip(p.clbits, ins.clbits)}
        return ["block", _circuit(p, bq, bc, ctx, depth + 1)]
    if isinstance(p, ParameterExpression):
        if not p.parameters:
            return _num(complex(p))
        return ["pexpr", str(p)]
    if isinstance(p, (bool, np.bool_)):
        return bool(p)
    if isinstance(p, (int, np.integer)):
        return int(p)
    if isinstance(p, (float, complex, np.floating, np.complexfloating)):
        return _num(p)
    if isinstance(p, np.ndarray):
        return _array(p)
    if isinstance(p, str):
        return p
    if p is None:
        return None
    if isinstance(p, range):
        return ["range", p.start, p.stop, p.step]
    if isinstance(p, (list, tuple)):
        return [_param(x, ins, qmap, cmap, ctx, depth) for x in p]
    return _object(p)


def _object(op: Any) -> Any:
    """Operations and parameters that are not plain values (for example Clifford objects)."""
    name = type(op).__name__
    tab = getattr(op, "tableau", None)
    if tab is not None:
        return ["obj", name, _array(np.asarray(tab))]
    if hasattr(op, "to_matrix"):
        nq = getattr(op, "num_qubits", 99)
        if nq is not None and nq <= 8:
            return ["obj", name, _array(np.asarray(op.to_matrix()))]
    raise Unencodable(f"no canonical form for {name}")


def _operation(ins: Any, qmap: Mapping, cmap: Mapping, ctx: _Ctx, depth: int) -> Any:
    op = ins.operation
    enc: list[Any] = [op.name, getattr(op, "num_qubits", None), getattr(op, "num_clbits", None)]
    params = getattr(op, "params", None)
    if params is None:
        enc.append(["noparams", _object(op)])
    else:
        enc.append([_param(p, ins, qmap, cmap, ctx, depth) for p in params])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        cond = getattr(op, "condition", None)
    if cond is not None:
        enc.append(["cond", _expr(cond, qmap, cmap)])
    target = getattr(op, "target", None) if op.name == "switch_case" else None
    if target is not None:
        enc.append(["switch", _expr(target, qmap, cmap),
                    [[repr(v) for v in vals] for vals, _ in op.cases_specifier()]])
    if hasattr(op, "ctrl_state") and hasattr(op, "base_gate"):
        enc.append(["ctrl", op.num_ctrl_qubits, int(op.ctrl_state), _gate_identity(op.base_gate, ctx, depth)])
    base = getattr(op, "base_op", None)
    if base is not None and hasattr(op, "modifiers"):
        enc.append(["annotated", _gate_identity(base, ctx, depth), [repr(m) for m in op.modifiers]])
    enc.append(["defn", _definition_key(op, ins, ctx, depth)])
    return enc


def _gate_identity(op: Any, ctx: _Ctx, depth: int) -> Any:
    params = getattr(op, "params", None)
    try:
        ps = [_num(p) if isinstance(p, (int, float, complex)) else str(p) for p in (params or [])]
    except Exception:
        ps = ["?"]
    return [op.name, ps, _definition_key(op, None, ctx, depth)]


def _definition_key(op: Any, ins: Any, ctx: _Ctx, depth: int) -> Any:
    """Return a key for the definition of a non-standard operation and record the definition in ctx."""
    name = op.name
    if name in NO_DEFINITION or ctx.definition_error is not None:
        return None
    std = ctx.standard.get(name)
    if std is not None and type(op) is std:
        return None
    if any(isinstance(p, np.ndarray) for p in (getattr(op, "params", None) or [])):
        return None
    if depth >= MAX_DEPTH:
        ctx.definition_error = f"definition depth above {MAX_DEPTH}"
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            definition = getattr(op, "definition", None)
    except Exception as exc:  # noqa: BLE001  synthesis can fail on odd inputs
        ctx.definition_error = f"{type(exc).__name__}: {exc}"[:200]
        return None
    if definition is None:
        return ["opaque", name]
    ctx.definition_ops += len(definition.data)
    if ctx.definition_ops > MAX_DEFINITION_OPS:
        ctx.definition_error = f"definitions above {MAX_DEFINITION_OPS} operations"
        return None
    qm = {q: i for i, q in enumerate(definition.qubits)}
    cm = {c: i for i, c in enumerate(definition.clbits)}
    body = _circuit(definition, qm, cm, ctx, depth + 1)
    key = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
    ctx.definitions.setdefault(f"{name}:{key}", body)
    return key


def _circuit(circ: Any, qmap: Mapping, cmap: Mapping, ctx: _Ctx, depth: int) -> Any:
    out = [["gp", _phase(circ.global_phase)]]
    for ins in circ.data:
        try:
            qs = [qmap[q] for q in ins.qubits]
            cs = [cmap[c] for c in ins.clbits]
        except KeyError as exc:
            raise Unencodable("instruction bit outside its circuit") from exc
        out.append([_operation(ins, qmap, cmap, ctx, depth), qs, cs])
    return out


# ----------------------------------------------------------------------------------------- fingerprint

def _digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=_json_default).encode()).hexdigest()


def _json_default(x: Any) -> Any:
    raise Unencodable(f"not JSON encodable: {type(x).__name__}")


@dataclass(frozen=True)
class Fingerprint:
    parts: dict[str, str]
    failed: dict[str, str] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return not self.failed

    @property
    def digest(self) -> str | None:
        """One digest for the whole fingerprint, or None when any part failed."""
        if self.failed:
            return None
        return _digest(sorted(self.parts.items()))

    def to_json(self) -> dict:
        return {"parts": self.parts, "failed": self.failed}

    @classmethod
    def from_json(cls, d: Mapping) -> "Fingerprint":
        return cls(dict(d["parts"]), dict(d.get("failed", {})))


def _try(parts: dict, failed: dict, name: str, fn: Callable[[], Any]) -> None:
    try:
        parts[name] = _digest(fn())
    except Exception as exc:  # noqa: BLE001  any failure makes this part unassessable, never equal
        failed[name] = f"{type(exc).__name__}: {exc}"[:200]


def _header(circ: Any) -> Any:
    h = [circ.num_qubits, circ.num_clbits,
         [[r.name, r.size] for r in circ.qregs], [[r.name, r.size] for r in circ.cregs],
         _phase(circ.global_phase)]
    if hasattr(circ, "iter_vars"):
        h.append(sorted([v.name, str(v.type)] for v in circ.iter_vars()))
    return h


def _layout(circ: Any) -> Any:
    layout = getattr(circ, "layout", None)
    if layout is None:
        return None
    return [list(layout.initial_index_layout(filter_ancillas=True)),
            list(layout.final_index_layout(filter_ancillas=True))]


def _value(v: Any, qidx: Callable[[Any], int]) -> Any:
    """Canonical encoding of a property-set value."""
    from qiskit.circuit import Bit, QuantumCircuit
    from qiskit.transpiler import Layout
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (float, complex, np.floating, np.complexfloating)):
        return _num(v)
    if isinstance(v, np.ndarray):
        return _array(v)
    if isinstance(v, Bit):
        return ["bit", qidx(v)]
    if isinstance(v, Layout):
        return ["layout", sorted([qidx(q), int(p)] for q, p in v.get_virtual_bits().items())]
    if isinstance(v, QuantumCircuit):
        return ["circuit", fingerprint(v).to_json()]
    if type(v).__name__ == "DAGCircuit":
        from qiskit.converters import dag_to_circuit
        return ["dag", fingerprint(dag_to_circuit(v)).to_json()]
    if isinstance(v, Mapping):
        items = [[_value(k, qidx), _value(x, qidx)] for k, x in v.items()]
        return ["map", sorted(items, key=lambda kv: json.dumps(kv[0], sort_keys=True))]
    if isinstance(v, (set, frozenset)):
        return ["set", sorted((_value(x, qidx) for x in v), key=lambda e: json.dumps(e, sort_keys=True))]
    if isinstance(v, (list, tuple)):
        return [_value(x, qidx) for x in v]
    return _object(v)


def fingerprint(circ: Any, property_set: Mapping | None = None, *, input_circuit: Any = None,
                ignore_keys: Iterable[str] = ()) -> Fingerprint:
    """Fingerprint ``circ`` (a QuantumCircuit). ``property_set`` adds one part per key. Bits in the property
    set are mapped to indices of ``input_circuit`` (default: ``circ``)."""
    parts: dict[str, str] = {}
    failed: dict[str, str] = {}
    _try(parts, failed, "header", lambda: _header(circ))
    ctx = _Ctx()

    def ops():
        qm = {q: i for i, q in enumerate(circ.qubits)}
        cm = {c: i for i, c in enumerate(circ.clbits)}
        return _circuit(circ, qm, cm, ctx, 0)

    _try(parts, failed, "ops", ops)
    if "ops" in parts:
        def definitions():
            if ctx.definition_error is not None:
                raise Unencodable(ctx.definition_error)
            return sorted(ctx.definitions.items())
        _try(parts, failed, "definitions", definitions)
    else:
        failed["definitions"] = "ops part failed"
    _try(parts, failed, "layout", lambda: _layout(circ))
    if property_set is not None:
        ref = input_circuit if input_circuit is not None else circ
        index = {}
        for i, q in enumerate(ref.qubits):
            index[q] = ["q", i]
        for i, c in enumerate(ref.clbits):
            index[c] = ["c", i]

        def qidx(b):
            if b not in index:
                raise Unencodable("property-set bit not in the reference circuit")
            return index[b]
        skip = set(ignore_keys)
        for key in sorted(property_set.keys(), key=str):
            if key in skip:
                continue
            val = property_set[key]
            _try(parts, failed, f"ps:{key}", lambda val=val: _value(val, qidx))
    return Fingerprint(parts, failed)


# ---------------------------------------------------------------------------------------------- compare

def compare(a: Fingerprint, b: Fingerprint, parts: Iterable[str] | None = None):
    """Three-valued comparison.

    FAIL         some part that both sides encoded differs, or a part exists on one side only
    UNASSESSABLE no encoded part differs, but some part failed on at least one side
    PASS         every part was encoded on both sides and all are equal
    """
    from .verdict import failed as fail_, passed, unassessable
    names = set(a.parts) | set(a.failed) | set(b.parts) | set(b.failed)
    if parts is not None:
        names &= set(parts)
    differ, missing, broken = [], [], []
    for n in sorted(names):
        in_a, in_b = n in a.parts, n in b.parts
        if in_a and in_b:
            if a.parts[n] != b.parts[n]:
                differ.append(n)
        elif n in a.failed or n in b.failed:
            broken.append(n)
        else:
            missing.append(n)
    if differ or missing:
        return fail_("fingerprint", "parts differ", differ=differ, one_sided=missing, unassessable=broken)
    if broken:
        asym = [n for n in broken if (n in a.failed) != (n in b.failed)]
        return unassessable("fingerprint", "parts could not be encoded", parts=broken, asymmetric=asym,
                            errors={n: a.failed.get(n) or b.failed.get(n) for n in broken})
    return passed("fingerprint")

"""Program generation by mutation of seed programs.

A mutant is a seed program with one to three operators applied to the body of its ``_seed`` function. Every
operator works on the syntax tree, records what it changed, and is reproducible from (seed id, rng seed).
Validity is decided by running the mutant on clean Qiskit (see qdiscover.corpus), not here.

Operators:

- ``gate_swap``: a gate method call becomes another gate of the same arity and parameter count
- ``angle``: a numeric gate argument becomes a boundary value (0, multiples of pi, tiny, negative)
- ``opt_level``: the optimisation level of transpile or generate_preset_pass_manager changes, or is added
- ``compile_option``: transpile gets a layout, routing or translation method, an approximation degree or a seed
- ``target_shape``: transpile gets a coupling map (line, ring, heavy hex, disconnected) and a basis set
- ``circuit_transform``: the circuit passed to a compiler call becomes its inverse, power, repetition,
  control, bit reversal or decomposition
- ``rerun``: a statement that runs a pass manager, a pass or transpile is repeated (reuse and statefulness)
- ``bind``: the circuit passed to a compiler call has all or some of its parameters bound first
- ``annotate``: the circuit passed to a compiler call is wrapped as one gate with an inverse, control or power
  modifier (an annotated operation), optionally followed by binding (``bind`` and ``annotate`` were added after
  the development pilot showed that no program wrapped, annotated and then bound a parameterised circuit)
"""
from __future__ import annotations

import ast
import copy
import hashlib
import random
from dataclasses import asdict, dataclass

ONE_Q = ["h", "x", "y", "z", "s", "sdg", "t", "tdg", "sx", "sxdg", "id"]
ONE_Q_PARAM = ["rx", "ry", "rz", "p"]
TWO_Q = ["cx", "cy", "cz", "ch", "swap", "ecr", "iswap", "dcx", "csx"]
TWO_Q_PARAM = ["crx", "cry", "crz", "cp", "rxx", "ryy", "rzz", "rzx"]
THREE_Q = ["ccx", "cswap", "ccz"]
GROUPS = [ONE_Q, ONE_Q_PARAM, TWO_Q, TWO_Q_PARAM, THREE_Q]
GATE_GROUP = {g: grp for grp in GROUPS for g in grp}
PARAM_GATES = set(ONE_Q_PARAM) | set(TWO_Q_PARAM) | {"u", "u1", "u2", "u3", "r", "cu", "rv", "xx_plus_yy",
                                                     "xx_minus_yy", "global_phase"}
ANGLES = ["0", "math.pi", "-math.pi / 2", "2 * math.pi", "1e-09", "3 * math.pi / 2", "-0.0", "math.pi / 4",
          "4 * math.pi"]
COMPILE_CALLS = {"transpile"}
PM_FACTORIES = {"generate_preset_pass_manager"}
COMPILE_OPTIONS = {
    "layout_method": ["'trivial'", "'dense'", "'sabre'"],
    "routing_method": ["'basic'", "'lookahead'", "'sabre'"],
    "translation_method": ["'translator'", "'synthesis'"],
    "approximation_degree": ["0.0", "0.5", "0.99", "1.0"],
    "seed_transpiler": ["0", "1", "12345"],
}
BASES = ["['cx', 'rz', 'sx', 'x']", "['cz', 'rz', 'sx', 'x']", "['ecr', 'rz', 'sx', 'x']",
         "['rzz', 'rz', 'rx', 'x']", "['u', 'cx']", "['cx', 'u3', 'u2', 'u1']"]
SHAPES = ["line", "ring", "heavy_hex", "split", "full"]
TRANSFORMS = ["inverse()", "power(2)", "power(0.5)", "repeat(2)", "control(1)", "reverse_bits()",
              "decompose()", "copy()"]

PRELUDE = '''import math as _qd_math
import math


def _qd_cmap(circ, shape):
    from qiskit.transpiler import CouplingMap
    n = max(getattr(circ, "num_qubits", 2) if not isinstance(circ, (list, tuple)) else
            max(c.num_qubits for c in circ), 2)
    if shape == "line":
        return CouplingMap.from_line(n + 1)
    if shape == "ring":
        return CouplingMap.from_ring(n + 1)
    if shape == "heavy_hex":
        d = 3
        while CouplingMap.from_heavy_hex(d).size() < n:
            d += 2
        return CouplingMap.from_heavy_hex(d)
    if shape == "split":
        a = CouplingMap.from_line(n + 1)
        edges = [e for e in a.get_edges() if set(e) != {n // 2, n // 2 + 1}]
        return CouplingMap(edges)
    return CouplingMap.from_full(n + 1)


def _qd_bind(circ, seed, partial):
    import random as _r
    if isinstance(circ, (list, tuple)) or not getattr(circ, "parameters", None):
        return circ
    rng = _r.Random(seed)
    params = list(circ.parameters)
    if partial and len(params) > 1:
        params = params[: max(1, len(params) // 2)]
    vals = [rng.choice([0.0, 0.5, -1.25, _qd_math.pi, 1e-9]) for _ in params]
    if partial:
        return circ.assign_parameters(dict(zip(params, vals)))
    return circ.assign_parameters(vals)          # full binding by sequence, in circuit parameter order


def _qd_annotate(circ, kind, seed):
    from qiskit import QuantumCircuit
    if isinstance(circ, (list, tuple)) or circ.num_clbits or circ.num_qubits == 0:
        return circ
    try:
        from qiskit.circuit import AnnotatedOperation, ControlModifier, InverseModifier, PowerModifier
    except ImportError:
        return circ
    gate = circ.to_gate()
    mod = {"inverse": InverseModifier(), "control": ControlModifier(1), "power": PowerModifier(2)}[kind]
    width = circ.num_qubits + (1 if kind == "control" else 0)
    out = QuantumCircuit(width)
    out.append(AnnotatedOperation(gate, [mod]), range(width))
    return _qd_bind(out, seed, True) if seed is not None else out
'''


@dataclass
class Mutant:
    id: str
    seed_id: str
    rng_seed: int
    operators: list[str]
    code: str

    def to_json(self) -> dict:
        return asdict(self)


def _seed_function(tree: ast.Module) -> ast.FunctionDef | None:
    for n in tree.body:
        if isinstance(n, ast.FunctionDef) and n.name == "_seed":
            return n
    return None


def _calls(fn: ast.AST):
    return [n for n in ast.walk(fn) if isinstance(n, ast.Call)]


def _name(call: ast.Call) -> str | None:
    f = call.func
    if isinstance(f, ast.Attribute):
        return f.attr
    if isinstance(f, ast.Name):
        return f.id
    return None


def _is_numeric(node: ast.AST) -> bool:
    try:
        ast.literal_eval(node)
        return isinstance(ast.literal_eval(node), (int, float))
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------------------------- operators

def op_gate_swap(fn, rng):
    cands = [c for c in _calls(fn) if isinstance(c.func, ast.Attribute) and c.func.attr in GATE_GROUP]
    if not cands:
        return None
    c = rng.choice(cands)
    group = [g for g in GATE_GROUP[c.func.attr] if g != c.func.attr]
    new = rng.choice(group)
    old = c.func.attr
    c.func.attr = new
    return f"gate_swap:{old}->{new}"


def op_angle(fn, rng):
    cands = [(c, i) for c in _calls(fn) if _name(c) in PARAM_GATES for i, a in enumerate(c.args) if _is_numeric(a)]
    if not cands:
        return None
    c, i = rng.choice(cands)
    val = rng.choice(ANGLES)
    c.args[i] = ast.parse(val.replace("math.", "_qd_math."), mode="eval").body
    return f"angle:{_name(c)}[{i}]={val}"


def op_opt_level(fn, rng):
    cands = [c for c in _calls(fn) if _name(c) in COMPILE_CALLS | PM_FACTORIES]
    if not cands:
        return None
    c = rng.choice(cands)
    lvl = rng.randrange(4)
    if _name(c) in PM_FACTORIES:
        for kw in c.keywords:
            if kw.arg == "optimization_level":
                kw.value = ast.Constant(lvl)
                return f"opt_level:pm={lvl}"
        if c.args:
            c.args[0] = ast.Constant(lvl)
            return f"opt_level:pm={lvl}"
        c.keywords.append(ast.keyword("optimization_level", ast.Constant(lvl)))
        return f"opt_level:pm={lvl}"
    for kw in c.keywords:
        if kw.arg == "optimization_level":
            kw.value = ast.Constant(lvl)
            return f"opt_level:transpile={lvl}"
    c.keywords.append(ast.keyword("optimization_level", ast.Constant(lvl)))
    return f"opt_level:transpile={lvl}"


def op_compile_option(fn, rng):
    cands = [c for c in _calls(fn) if _name(c) in COMPILE_CALLS | PM_FACTORIES]
    if not cands:
        return None
    c = rng.choice(cands)
    key = rng.choice(sorted(COMPILE_OPTIONS))
    val = rng.choice(COMPILE_OPTIONS[key])
    c.keywords = [k for k in c.keywords if k.arg != key]
    c.keywords.append(ast.keyword(key, ast.parse(val, mode="eval").body))
    return f"compile_option:{key}={val}"


def op_target_shape(fn, rng):
    cands = [c for c in _calls(fn) if _name(c) in COMPILE_CALLS and c.args]
    if not cands:
        return None
    c = rng.choice(cands)
    if any(k.arg in ("target", "backend") for k in c.keywords):
        return None
    shape = rng.choice(SHAPES)
    basis = rng.choice(BASES)
    circ = copy.deepcopy(c.args[0])
    c.keywords = [k for k in c.keywords if k.arg not in ("coupling_map", "basis_gates")]
    c.keywords.append(ast.keyword("coupling_map", ast.Call(ast.Name("_qd_cmap", ast.Load()),
                                                            [circ, ast.Constant(shape)], [])))
    c.keywords.append(ast.keyword("basis_gates", ast.parse(basis, mode="eval").body))
    return f"target_shape:{shape}:{basis}"


def _compiler_input_calls(fn):
    out = []
    for c in _calls(fn):
        nm = _name(c)
        if nm in COMPILE_CALLS and c.args:
            out.append((c, 0))
        elif nm == "run" and c.args:
            out.append((c, 0))
        elif isinstance(c.func, ast.Call) and c.args:      # Pass(...)(circuit)
            out.append((c, 0))
    return out


def _transform(fn, rng):
    cands = _compiler_input_calls(fn)
    if not cands:
        return None
    c, i = rng.choice(cands)
    t = rng.choice(TRANSFORMS)
    meth, _, rest = t.partition("(")
    args = ast.parse(f"f({rest}", mode="eval").body.args
    c.args[i] = ast.Call(ast.Attribute(c.args[i], meth, ast.Load()), args, [])
    return f"circuit_transform:{t}"


def op_rerun(fn, rng):
    holders = []
    for node in ast.walk(fn):
        for fld in ("body", "orelse"):
            stmts = getattr(node, fld, None)
            if not isinstance(stmts, list):
                continue
            for k, s in enumerate(stmts):
                if isinstance(s, (ast.Expr, ast.Assign)) and any(
                        _name(c) in ("run", "transpile") or isinstance(c.func, ast.Call) for c in _calls(s)):
                    holders.append((stmts, k))
    if not holders:
        return None
    stmts, k = rng.choice(holders)
    stmts.insert(k + 1, copy.deepcopy(stmts[k]))
    return "rerun"


def op_bind(fn, rng):
    cands = _compiler_input_calls(fn)
    if not cands:
        return None
    c, i = rng.choice(cands)
    partial = rng.random() < 0.5
    c.args[i] = ast.Call(ast.Name("_qd_bind", ast.Load()),
                         [c.args[i], ast.Constant(rng.randrange(10**6)), ast.Constant(partial)], [])
    return f"bind:{'partial' if partial else 'full'}"


def op_annotate(fn, rng):
    cands = _compiler_input_calls(fn)
    if not cands:
        return None
    c, i = rng.choice(cands)
    kind = rng.choice(["inverse", "control", "power"])
    then_bind = rng.random() < 0.5
    c.args[i] = ast.Call(ast.Name("_qd_annotate", ast.Load()),
                         [c.args[i], ast.Constant(kind), ast.Constant(rng.randrange(10**6) if then_bind else None)], [])
    return f"annotate:{kind}{':bind' if then_bind else ''}"


OPERATORS = {
    "gate_swap": op_gate_swap,
    "angle": op_angle,
    "opt_level": op_opt_level,
    "compile_option": op_compile_option,
    "target_shape": op_target_shape,
    "circuit_transform": _transform,
    "rerun": op_rerun,
    "bind": op_bind,
    "annotate": op_annotate,
}


def transplant(seed_id: str, code: str, pool: list[tuple[str, bytes]], rng_seed: int) -> Mutant | None:
    """Replace the input of one compiler call of a seed by a circuit recorded from another seed (QPY bytes,
    embedded in the program so it stays self-contained)."""
    import base64
    if not pool:
        return None
    rng = random.Random(f"tx|{seed_id}|{rng_seed}")
    tree = ast.parse(code)
    fn = _seed_function(tree)
    if fn is None:
        return None
    cands = _compiler_input_calls(fn)
    if not cands:
        return None
    c, i = rng.choice(cands)
    name, data = rng.choice(pool)
    c.args[i] = ast.Name("_qd_tx", ast.Load())
    ast.fix_missing_locations(tree)
    b64 = base64.b64encode(data).decode()
    head = ("import base64 as _qd_b64, io as _qd_io\nfrom qiskit import qpy as _qd_qpy\n"
            f"_qd_tx = _qd_qpy.load(_qd_io.BytesIO(_qd_b64.b64decode('{b64}')))[0]\n")
    mcode = PRELUDE + "\n" + head + "\n" + ast.unparse(tree) + "\n"
    mid = hashlib.sha256(mcode.encode()).hexdigest()[:16]
    return Mutant(mid, seed_id, rng_seed, [f"transplant:{name}"], mcode)


def mutate(seed_id: str, code: str, rng_seed: int, *, max_ops: int = 3) -> Mutant | None:
    """Apply 1 to ``max_ops`` operators. Returns None when no operator applies."""
    rng = random.Random(f"{seed_id}|{rng_seed}")
    tree = ast.parse(code)
    fn = _seed_function(tree)
    if fn is None:
        return None
    applied: list[str] = []
    names = list(OPERATORS)
    for _ in range(rng.randint(1, max_ops)):
        order = names[:]
        rng.shuffle(order)
        for nm in order:
            r = OPERATORS[nm](fn, rng)
            if r:
                applied.append(r)
                break
    if not applied:
        return None
    ast.fix_missing_locations(tree)
    body = ast.unparse(tree)
    mcode = PRELUDE + "\n\n" + body + "\n"
    mid = hashlib.sha256(mcode.encode()).hexdigest()[:16]
    return Mutant(mid, seed_id, rng_seed, applied, mcode)

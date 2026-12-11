"""Run programs in a fresh interpreter. Started by qdiscover.execute as

    python -I _child.py <spec.json> <result>

A spec holds either one program (``code``) or a batch (``programs``: a list of ``{"name", "code"}``). A single
program writes one JSON object to ``result``. A batch appends one JSON line per program to ``result`` as soon as
the program finishes, so the parent can tell which program hung or killed the interpreter and resume after it.

The child imports nothing from the environment except Qiskit and, when the spec gives ``pkg_path``, qdiscover
(for fingerprints and in-run oracles). Compiler entry points are wrapped so that every outermost call is
recorded with fingerprints of its input and output, and so that an exception is classified by stage:

- ``transformation``: raised inside transpile, a pass manager run, a standalone pass call or a pass ``run``
- ``construction``: raised anywhere else (building, binding, copying the input)

With ``checks`` the child also runs oracles on every recorded call:

- ``semantic``: the call's output implements its input (qdiscover.oracles.semantic_equivalence)
- ``reuse``: a pass manager run again on a copy of the same input gives the same fingerprint
- ``params``: every parameter used by an operation of the input (inside annotated and controlled operations
  too) is reported by the circuit's ``parameters``
"""
import json
import re
import sys
import time
import traceback
import warnings

_STATE = {"depth": 0, "calls": [], "asserts": [], "fp": None, "checks": (), "sem": None, "max_qubits": 10,
          "tc": None}


def _soft_assert(kind, thunk):
    """Evaluate a developer assertion and record pass, fail or error without stopping the program."""
    rec = [kind, None, ""]
    _STATE["asserts"].append(rec)
    if _STATE["depth"] == 0:
        _STATE["depth"] += 1          # compiler calls inside an assertion are not recorded as program calls
        try:
            _do_assert(rec, kind, thunk)
        finally:
            _STATE["depth"] -= 1


def _do_assert(rec, kind, thunk):
    try:
        args, kw = thunk()
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, KeyboardInterrupt):
            raise
        rec[1], rec[2] = "error", type(exc).__name__
        return
    if _STATE["tc"] is None:
        import unittest
        _STATE["tc"] = unittest.TestCase()
        _STATE["tc"].maxDiff = 0
    fn = getattr(_STATE["tc"], kind, None)
    if fn is None:
        rec[1] = "unknown"
        return
    try:
        fn(*args, **kw)
        rec[1] = "pass"
    except AssertionError:
        rec[1] = "fail"
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, KeyboardInterrupt):
            raise
        rec[1], rec[2] = "error", type(exc).__name__
_PANIC = re.compile(r"panicked at ([^\s:]+:\d+)")


def _is_circ(x):
    from qiskit import QuantumCircuit
    return isinstance(x, QuantumCircuit)


def _as_circ(x):
    """A circuit copy of a circuit or DAG argument, or None."""
    try:
        if _is_circ(x):
            return x.copy()
        if type(x).__name__ == "DAGCircuit":
            from qiskit.converters import dag_to_circuit
            return dag_to_circuit(x)
    except Exception:  # noqa: BLE001
        return None
    return None


def _fp(x):
    fp = _STATE["fp"]
    if fp is None:
        return None
    try:
        if _is_circ(x):
            return fp(x).to_json()
        if isinstance(x, (list, tuple)) and x and all(_is_circ(c) for c in x):
            return [fp(c).to_json() for c in x]
        if type(x).__name__ == "DAGCircuit":
            from qiskit.converters import dag_to_circuit
            return fp(dag_to_circuit(x)).to_json()
    except Exception as exc:  # noqa: BLE001
        return {"parts": {}, "failed": {"all": f"{type(exc).__name__}: {exc}"[:200]}}
    return None


def _op_parameters(op, depth=0):
    """Parameters used by an operation, looking inside annotated and controlled operations."""
    found = set()
    if depth > 6:
        return found
    for p in getattr(op, "params", None) or []:
        ps = getattr(p, "parameters", None)
        if ps:
            found |= set(ps)
        if _is_circ(p):
            found |= set(p.parameters)
    for attr in ("base_op", "base_gate"):
        inner = getattr(op, attr, None)
        if inner is not None:
            found |= _op_parameters(inner, depth + 1)
    return found


def _param_contract(circ):
    """Every parameter used by an operation of ``circ`` is reported by ``circ.parameters``."""
    used = set()
    for ins in circ.data:
        used |= _op_parameters(ins.operation)
    gp = getattr(circ.global_phase, "parameters", None)
    if gp:
        used |= set(gp)
    missing = used - set(circ.parameters)
    return ["fail", f"{len(missing)} parameters not reported"] if missing else ["pass", ""]


def _checks(rec, entry, orig, args, kwargs, first_arg, inp, out, arg_name):
    checks = _STATE["checks"]
    res = {}
    if "params" in checks and inp is not None:
        try:
            res["params"] = _param_contract(inp)
        except Exception as exc:  # noqa: BLE001
            res["params"] = ["unassessable", type(exc).__name__]
    if "semantic" in checks and inp is not None:
        outc = _as_circ(out)
        if outc is not None:
            try:
                r = _STATE["sem"](inp, outc, max_qubits=_STATE["max_qubits"])
                res["semantic"] = [r.verdict.value, r.reason[:80]]
            except Exception as exc:  # noqa: BLE001
                res["semantic"] = ["unassessable", f"oracle error {type(exc).__name__}"]
    if "reuse" in checks and entry == "passmanager.run" and inp is not None and _is_circ(out):
        try:
            if len(args) > first_arg:
                again = orig(*args[:first_arg], inp.copy(), *args[first_arg + 1:], **kwargs)
            else:
                again = orig(*args, **{**kwargs, arg_name: inp.copy()})
            a, b = _STATE["fp"](out), _STATE["fp"](again)
            if a.failed or b.failed:
                res["reuse"] = ["unassessable", "fingerprint part failed"]
            elif a.parts == b.parts:
                res["reuse"] = ["pass", ""]
            else:
                res["reuse"] = ["fail", ",".join(k for k in a.parts if a.parts[k] != b.parts.get(k))]
        except BaseException as exc:  # noqa: BLE001
            if isinstance(exc, KeyboardInterrupt):
                raise
            res["reuse"] = ["fail", f"rerun raised {type(exc).__name__}"]
    if res:
        rec["checks"] = res


def _record_input(arg):
    """Save a small circuit that reaches a compiler entry point, as QPY, for input transplant."""
    try:
        if not _is_circ(arg) or arg.num_qubits > 8 or len(arg.data) > 300 or arg.num_qubits == 0:
            return
        import hashlib
        import io
        from qiskit import qpy
        buf = io.BytesIO()
        qpy.dump(arg, buf)
        data = buf.getvalue()
        name = hashlib.sha256(data).hexdigest()[:16]
        import os
        path = os.path.join(_STATE["record_dir"], f"{arg.num_qubits}_{name}.qpy")
        if not os.path.exists(path):
            with open(path, "wb") as f:
                f.write(data)
    except Exception:  # noqa: BLE001  recording is best effort
        pass


def _wrap(owner, attr, entry, first_arg):
    import inspect
    orig = getattr(owner, attr)
    try:
        params = list(inspect.signature(orig).parameters)
        arg_name = params[first_arg] if len(params) > first_arg else None
    except (TypeError, ValueError):
        arg_name = None

    def wrapper(*args, **kwargs):
        outer = _STATE["depth"] == 0
        rec = None
        inp = None
        if outer:
            if len(args) > first_arg:
                arg = args[first_arg]
            else:
                arg = kwargs.get(arg_name) if arg_name else None
            if _STATE.get("record_dir"):
                _record_input(arg)
            rec = {"entry": entry, "input": _fp(arg), "n": len(_STATE["calls"])}
            if first_arg == 1 and args:
                rec["object"] = type(args[0]).__name__
            if _STATE["checks"]:
                inp = _as_circ(arg)
        _STATE["depth"] += 1
        t0 = time.process_time()
        try:
            out = orig(*args, **kwargs)
            if rec is not None:
                rec["cpu_s"] = time.process_time() - t0
                rec["output"] = _fp(out)
                if _STATE["checks"]:
                    _checks(rec, entry, orig, args, kwargs, first_arg, inp, out, arg_name)
        except BaseException as exc:
            if not hasattr(exc, "_qd_stage"):
                try:
                    exc._qd_stage = "transformation"
                    exc._qd_entry = entry
                except Exception:  # noqa: BLE001
                    pass
            if rec is not None:
                rec.update(error=type(exc).__name__, cpu_s=time.process_time() - t0)
                _STATE["calls"].append(rec)
            raise
        finally:
            _STATE["depth"] -= 1
        if rec is not None:
            _STATE["calls"].append(rec)
        return out
    wrapper.__wrapped__ = orig
    setattr(owner, attr, wrapper)
    return wrapper


def _instrument():
    import qiskit
    import qiskit.compiler
    import qiskit.compiler.transpiler as ct
    from qiskit.passmanager import BasePassManager    # public name, stable across releases
    from qiskit.transpiler.basepasses import BasePass
    w = _wrap(ct, "transpile", "transpile", 0)
    for mod in (qiskit, qiskit.compiler):
        if getattr(mod, "transpile", None) is w.__wrapped__:
            setattr(mod, "transpile", w)
    _wrap(BasePassManager, "run", "passmanager.run", 1)
    _wrap(BasePass, "__call__", "pass.__call__", 1)
    # DAG-level calls (pass.run(dag)) are defined per pass class, so wrap each class's own run
    import qiskit.transpiler.passes  # noqa: F401  (load every pass class)
    seen, todo = set(), list(BasePass.__subclasses__())
    while todo:
        cls = todo.pop()
        if cls in seen:
            continue
        seen.add(cls)
        todo.extend(cls.__subclasses__())
        if "run" in cls.__dict__ and callable(cls.__dict__["run"]):
            try:
                _wrap(cls, "run", "pass.run", 1)
            except (TypeError, AttributeError):
                pass


def _frame(exc):
    m = _PANIC.search(str(exc))
    if m:
        return m.group(1) + ":<rust>"
    best = None
    for fs in traceback.extract_tb(exc.__traceback__):
        f = fs.filename.replace("\\", "/")
        i = f.rfind("/qiskit/")
        if i >= 0:
            best = f"{f[i + 1:]}:{fs.lineno}:{fs.name}"
    return best


_RNG = {"orig": None, "count": 0}


def _determinism():
    """Make unseeded randomness reproducible: seed the global generators and give every unseeded
    ``numpy.random.default_rng()`` call a fixed seed from a per-program counter. Many developer tests build
    unseeded random backends, which otherwise makes the same program behave differently between runs."""
    import random
    random.seed(0)
    try:
        import numpy as np
    except ImportError:
        return
    np.random.seed(0)
    _RNG["count"] = 0
    if _RNG["orig"] is None:
        _RNG["orig"] = np.random.default_rng

        def default_rng(seed=None, *a, **k):
            if seed is None:
                _RNG["count"] += 1
                seed = 1_000_003 * _RNG["count"]
            return _RNG["orig"](seed, *a, **k)
        np.random.default_rng = default_rng


def _run_one(code, name):
    if _STATE.get("deterministic", True):
        _determinism()
    _STATE["calls"] = []
    _STATE["asserts"] = []
    _STATE["depth"] = 0
    res = {"status": "ok"}
    t0 = time.process_time()
    try:
        ns = {"__name__": "__qdiscover_program__", "_qd_assert": _soft_assert}
        exec(compile(code, name, "exec"), ns)
        outs = ns.get("OUTPUTS")
        if isinstance(outs, dict):
            res["outputs"] = {str(k): _fp(v) for k, v in outs.items()}
    except BaseException as exc:  # noqa: BLE001  Rust panics are BaseException
        if isinstance(exc, KeyboardInterrupt):
            raise
        res = {"status": "error", "exc_type": type(exc).__name__, "message": str(exc)[:2000],
               "frame": _frame(exc), "stage": getattr(exc, "_qd_stage", "construction"),
               "entry": getattr(exc, "_qd_entry", None)}
    res["calls"] = _STATE["calls"]
    res["asserts"] = [a[:2] for a in _STATE["asserts"]]
    res["program_cpu_s"] = time.process_time() - t0
    return res


def main():
    spec = json.load(open(sys.argv[1]))
    out_path = sys.argv[2]
    warnings.filterwarnings("ignore")
    if spec.get("pkg_path"):
        sys.path.insert(0, spec["pkg_path"])
    _STATE["deterministic"] = spec.get("deterministic", True)
    _STATE["record_dir"] = spec.get("record_inputs")
    t_start = time.process_time()
    setup_error = None
    try:
        if spec.get("fingerprints", True) and spec.get("pkg_path"):
            from qdiscover.fingerprint import fingerprint
            _STATE["fp"] = fingerprint
        if spec.get("checks") and spec.get("pkg_path"):
            from qdiscover.oracles import semantic_equivalence
            _STATE["sem"] = semantic_equivalence
            _STATE["checks"] = tuple(spec["checks"])
            _STATE["max_qubits"] = spec.get("max_qubits", 10)
        if spec.get("instrument", True):
            _instrument()
    except BaseException as exc:  # noqa: BLE001  the installation itself is broken
        setup_error = {"status": "error", "exc_type": type(exc).__name__, "message": str(exc)[:2000],
                       "frame": _frame(exc), "stage": "import", "calls": []}
    setup_cpu = time.process_time() - t_start
    if "programs" not in spec:
        res = setup_error or _run_one(spec["code"], spec.get("name", "<program>"))
        res["setup_cpu_s"] = setup_cpu
        with open(out_path, "w") as f:
            json.dump(res, f)
        return
    with open(out_path, "a") as f:
        for p in spec["programs"]:
            res = dict(setup_error) if setup_error else _run_one(p["code"], p["name"])
            res["name"] = p["name"]
            res["setup_cpu_s"] = setup_cpu
            f.write(json.dumps(res) + "\n")
            f.flush()


if __name__ == "__main__":
    main()

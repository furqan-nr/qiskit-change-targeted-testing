"""Triage of alarms: minimisation, deduplication and export as pytest tests.

``minimise`` applies delta debugging (ddmin) to the statements of a program's ``_seed`` function, then to the
statements inside nested blocks, keeping a reduction only while ``still_fails(code)`` holds. The predicate is
supplied by the caller and normally reruns the program on clean and target Qiskit (alarm on target, no alarm on
clean).

``signature`` groups alarms by cause: oracle, exception type and innermost Qiskit frame for crashes, the
oracle and pass for semantic and reuse alarms, and the assertion kind for assertion alarms.

``to_pytest`` writes a deterministic test that fails on the faulty installation and passes on clean Qiskit.
"""
from __future__ import annotations

import ast
from typing import Callable


def _body_holders(fn: ast.FunctionDef) -> list[list]:
    holders = [fn.body]
    for n in ast.walk(fn):
        for fld in ("body", "orelse", "finalbody"):
            v = getattr(n, fld, None)
            if isinstance(v, list) and v is not fn.body and v and isinstance(v[0], ast.stmt):
                holders.append(v)
    return holders


def _fn(tree: ast.Module) -> ast.FunctionDef | None:
    return next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_seed"), None)


def _ddmin(items: list, test: Callable[[list], bool]) -> list:
    n = 2
    while len(items) >= 2:
        chunk = max(1, len(items) // n)
        subsets = [items[i:i + chunk] for i in range(0, len(items), chunk)]
        reduced = False
        for i in range(len(subsets)):
            complement = [x for j, s in enumerate(subsets) if j != i for x in s]
            if complement and test(complement):
                items, n, reduced = complement, max(n - 1, 2), True
                break
        if not reduced:
            if n >= len(items):
                break
            n = min(len(items), n * 2)
    return items


def minimise(code: str, still_fails: Callable[[str], bool], *, max_tests: int = 200) -> tuple[str, int]:
    """Return (minimised code, predicate calls). The original must fail."""
    tree = ast.parse(code)
    fn = _fn(tree)
    if fn is None:
        return code, 0
    calls = 0

    def check(t: ast.Module) -> bool:
        nonlocal calls
        if calls >= max_tests:
            return False
        calls += 1
        src = ast.unparse(ast.fix_missing_locations(t))
        try:
            compile(src, "m", "exec")
        except SyntaxError:
            return False
        return still_fails(src)

    changed = True
    while changed and calls < max_tests:
        changed = False
        fn = _fn(tree)
        for idx in range(len(_body_holders(fn))):
            holder = _body_holders(_fn(tree))[idx] if idx < len(_body_holders(_fn(tree))) else None
            if holder is None or len(holder) < 2:
                continue
            orig = list(holder)

            def test(sub, holder=holder):
                holder[:] = sub
                ok = check(tree)
                holder[:] = orig
                return ok
            best = _ddmin(orig, test)
            if len(best) < len(orig):
                holder[:] = best
                changed = True
                break
    return ast.unparse(ast.fix_missing_locations(tree)) + "\n", calls


def signature(alarm: dict) -> tuple:
    o = alarm.get("oracle")
    if o == "crash":
        return (o, alarm.get("exc_type"), alarm.get("frame"))
    if o in ("semantic", "reuse"):
        return (o, alarm.get("entry"), alarm.get("object"))
    if o == "assert":
        return (o, alarm.get("kind"))
    return (o,)


def to_pytest(name: str, code: str, *, qiskit_version: str, fault: str | None, alarm: dict) -> str:
    """A standalone pytest test. Soft assertions become real assertions; a crash alarm runs the program."""
    from .seeds import SOFT_PRELUDE
    body = code.replace(SOFT_PRELUDE, "")
    header = (f'"""Regression test found by qdiscover.\n\nQiskit {qiskit_version}. Alarm: {signature(alarm)}.'
              f'{" Development fault " + fault + "." if fault else ""}\n"""\nimport unittest\n\n'
              "_TC = unittest.TestCase()\n\n\ndef _qd_assert(kind, thunk):\n"
              "    args, kw = thunk()\n    getattr(_TC, kind)(*args, **kw)\n\n\n")
    safe = "".join(ch if ch.isalnum() else "_" for ch in name)[:60]
    indented = "\n".join("    " + line if line else "" for line in body.splitlines())
    return header + f"def test_{safe}():\n{indented}\n"


def expected_from_clean(clean_row: dict, checks: tuple = ("semantic", "reuse", "params")) -> dict:
    """What clean Qiskit did: the run succeeded, and these checks and assertions passed."""
    calls = []
    for i, c in enumerate(clean_row.get("calls", [])):
        for name in checks:
            v = (c.get("checks") or {}).get(name)
            if v and v[0] == "pass":
                calls.append([i, name])
    asserts = [i for i, a in enumerate(clean_row.get("asserts", [])) if a[1] == "pass"]
    return {"status": "ok", "checks": calls, "asserts": asserts}


def to_regression_test(name: str, code: str, expected: dict, *, qiskit_version: str, note: str = "") -> str:
    """A pytest test that runs the program through qdiscover's runner and requires clean Qiskit's behaviour:
    no error, and every check and assertion that passed on clean Qiskit passes again."""
    safe = "".join(ch if ch.isalnum() else "_" for ch in name)[:60]
    return (f'"""Regression test distilled by qdiscover from a generated program.\n\n'
            f"Expected behaviour recorded on clean Qiskit {qiskit_version}. {note}\n"
            '"""\nimport sys\n\nfrom qdiscover.execute import run_batch\n\n'
            f"PROGRAM = {code!r}\n\nEXPECTED = {expected!r}\n\n\n"
            f"def test_{safe}():\n"
            '    row = run_batch([{"name": "p", "code": PROGRAM}], python=sys.executable,\n'
            '                    checks=("semantic", "reuse", "params"))[0][0]\n'
            '    assert row["status"] == EXPECTED["status"], (row.get("exc_type"), row.get("message", "")[:300])\n'
            '    calls = row.get("calls", [])\n'
            '    for i, name in EXPECTED["checks"]:\n'
            '        assert i < len(calls), f"call {i} missing"\n'
            '        got = (calls[i].get("checks") or {}).get(name, ["missing"])\n'
            '        assert got[0] == "pass", (i, name, got)\n'
            '    asserts = row.get("asserts", [])\n'
            '    for i in EXPECTED["asserts"]:\n'
            '        assert i < len(asserts) and asserts[i][1] == "pass", (i, asserts[i] if i < len(asserts) else None)\n')


def prune_unused(code: str) -> str:
    """Drop top-level functions, assignments and imports that nothing else in the program uses."""
    tree = ast.parse(code)
    changed = True
    while changed:
        changed = False
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        used |= {n.value.id for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
        keep = []
        for node in tree.body:
            names = None
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name != "_seed":
                names = {node.name}
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names = {(a.asname or a.name).split(".")[0] for a in node.names}
            elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
                names = {t.id for t in node.targets}
            if names is not None and not names & used and not any(n.startswith("_qd_assert") for n in names):
                changed = True
                continue
            keep.append(node)
        tree.body = keep
    return ast.unparse(tree) + "\n"

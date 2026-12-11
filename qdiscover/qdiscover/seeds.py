"""Seed extraction from Qiskit's developer tests.

Each test method that can stand alone becomes a seed program:

1. assertion statements (``self.assert*``) are removed and counted
2. ``with self.assertRaises...`` blocks are removed (they expect an error, so they are not valid seeds)
3. ``with self.subTest / assertWarns / assertLogs`` blocks are unwrapped
4. the body runs inside a function, preceded by exactly the imports and module-level helpers it uses

With ``inline_fixtures`` the class attributes, ``setUp`` body and helper methods (including those of base
classes in the same module) are inlined: ``self.x`` becomes the local name ``_qd_self_x`` and a helper method
becomes a nested function.

A test is dropped, with a counted reason, when it is parameterised, skipped, still uses ``self`` after these
steps, uses names that cannot be resolved, or uses no Qiskit name.

Leakage control is the caller's job: pass ``exclude_tests`` (pairs of path and test name) and ``exclude_files``,
and extract only from a reference that the leakage audit shows to be clean.
"""
from __future__ import annotations

import ast
import builtins
import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

BUILTINS = set(dir(builtins))
SKIP_IMPORT_ROOTS = ("test", "ddt", "unittest", "hypothesis", "qiskit.test", "pytest")
PARAM_DECORATORS = {"data", "idata", "combine", "unpack", "file_data", "named_data"}
SKIP_DECORATORS = {"skip", "skipIf", "skipUnless", "expectedFailure"}
UNWRAP_WITH = {"subTest", "assertWarns", "assertWarnsRegex", "assertLogs", "assertNoLogs"}
DROP_WITH = {"assertRaises", "assertRaisesRegex"}
COMPILER_MODULES = ("qiskit.transpiler", "qiskit.compiler", "qiskit.synthesis", "qiskit.converters",
                    "qiskit.dagcircuit", "qiskit.passmanager")
COMPILER_NAMES = {"transpile", "generate_preset_pass_manager", "PassManager", "StagedPassManager"}
COMPILATION_TEST_DIRS = ("circuit", "transpiler", "compiler", "dagcircuit", "synthesis", "converters",
                         "passmanager", "quantum_info")


@dataclass
class Seed:
    id: str
    path: str
    test_class: str
    test_name: str
    code: str
    qiskit_names: list[str]
    methods: list[str]
    compiler: bool
    asserts_removed: int
    raises_blocks_removed: int
    soft_asserts: int = 0
    sha256: str = ""

    def to_json(self) -> dict:
        return asdict(self)


# ------------------------------------------------------------------------------------- name analysis

def _stored_names(node: ast.AST) -> set[str]:
    out: set[str] = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            out.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
            if not isinstance(n, ast.ClassDef):
                a = n.args
                for arg in a.posonlyargs + a.args + a.kwonlyargs + ([a.vararg] if a.vararg else []) + \
                        ([a.kwarg] if a.kwarg else []):
                    out.add(arg.arg)
        elif isinstance(n, ast.Lambda):
            for arg in n.args.args + n.args.kwonlyargs:
                out.add(arg.arg)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            out.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                out.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, ast.arg):
            out.add(n.arg)
    return out


def _loaded_names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}


def _free_names(node: ast.AST) -> set[str]:
    return _loaded_names(node) - _stored_names(node) - BUILTINS


def _uses_self(node: ast.AST) -> bool:
    return "self" in _loaded_names(node) or "cls" in _loaded_names(node)


def _decorator_names(fn: ast.FunctionDef) -> set[str]:
    out = set()
    for d in fn.decorator_list:
        t = d.func if isinstance(d, ast.Call) else d
        if isinstance(t, ast.Attribute):
            out.add(t.attr)
        elif isinstance(t, ast.Name):
            out.add(t.id)
    return out


# ------------------------------------------------------------------------------------- transformation

def _self_call(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
            isinstance(node.func.value, ast.Name) and node.func.value.id == "self":
        return node.func.attr
    return None


SOFT_ASSERTS = frozenset(n for n in dir(__import__("unittest").TestCase) if n.startswith("assert")
                         and n not in DROP_WITH and n not in UNWRAP_WITH)
SOFT_PRELUDE = """if '_qd_assert' not in globals():
    def _qd_assert(kind, thunk):
        pass
"""


class _Strip(ast.NodeTransformer):
    """Removes assertions, or with ``soft=True`` turns standard unittest assertions into soft assertions:
    ``_qd_assert('assertEqual', lambda: ((a, b), {kw}))``. The runner evaluates and records a soft assertion
    without stopping the program."""

    def __init__(self, soft: bool = False) -> None:
        self.asserts = 0
        self.soft_asserts = 0
        self.raises = 0
        self.soft = soft

    def visit_Expr(self, node: ast.Expr):
        name = _self_call(node.value)
        if name and (name.startswith("assert") or name in ("fail", "skipTest")):
            self.asserts += 1
            if self.soft and name in SOFT_ASSERTS:
                call = node.value
                packed = ast.Tuple([ast.Tuple(list(call.args), ast.Load()),
                                    ast.Dict([k.arg if k.arg is None else ast.Constant(k.arg) for k in call.keywords],
                                             [k.value for k in call.keywords])], ast.Load())
                packed.elts[1].keys = [None if k.arg is None else ast.Constant(k.arg) for k in call.keywords]
                lam = ast.Lambda(ast.arguments(posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[],
                                               defaults=[]), packed)
                self.soft_asserts += 1
                return ast.Expr(ast.Call(ast.Name("_qd_assert", ast.Load()), [ast.Constant(name), lam], []))
            return None
        return self.generic_visit(node)

    def visit_With(self, node: ast.With):
        names = [_self_call(it.context_expr) for it in node.items]
        if any(n in DROP_WITH for n in names):
            self.raises += 1
            return None
        if names and all(n in UNWRAP_WITH for n in names):
            body = [self.visit(s) for s in node.body]
            return [b for s in body for b in (s if isinstance(s, list) else [s]) if b is not None]
        return self.generic_visit(node)

    def generic_visit(self, node):
        node = super().generic_visit(node)
        for fld in ("body", "orelse", "finalbody"):
            stmts = getattr(node, fld, None)
            if isinstance(stmts, list) and fld == "body" and not stmts and not isinstance(node, ast.Module):
                stmts.append(ast.Pass())
        return node


# ------------------------------------------------------------------------------------- module context

class _Module:
    def __init__(self, tree: ast.Module) -> None:
        self.imports: dict[str, tuple[ast.stmt, str]] = {}   # bound name -> (statement, qualified name)
        self.defs: dict[str, ast.stmt] = {}
        for node in tree.body:
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name.startswith(SKIP_IMPORT_ROOTS) and not a.name.startswith("qiskit."):
                        continue
                    bound = a.asname or a.name.split(".")[0]
                    stmt = ast.Import(names=[ast.alias(name=a.name, asname=a.asname)])
                    self.imports[bound] = (stmt, a.name if a.asname else a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                if node.module == "test" or node.module.startswith(SKIP_IMPORT_ROOTS):
                    continue
                for a in node.names:
                    bound = a.asname or a.name
                    stmt = ast.ImportFrom(module=node.module, names=[ast.alias(name=a.name, asname=a.asname)],
                                          level=0)
                    self.imports[bound] = (stmt, f"{node.module}.{a.name}")
            elif isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not _is_test_class(node):
                self.defs[node.name] = node
            elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
                for t in node.targets:
                    self.defs[t.id] = node

    def resolve(self, names: set[str]) -> tuple[list[ast.stmt], list[ast.stmt], set[str], set[str]]:
        """Return (imports, definitions, qualified qiskit names, unresolved) for a closure of names."""
        imports, defs, qual, missing = {}, {}, set(), set()
        todo = list(names)
        seen: set[str] = set()
        while todo:
            n = todo.pop()
            if n in seen:
                continue
            seen.add(n)
            if n in self.imports:
                stmt, q = self.imports[n]
                imports[n] = stmt
                if q.startswith("qiskit"):
                    qual.add(q)
            elif n in self.defs:
                d = self.defs[n]
                if _uses_self(d) and not isinstance(d, ast.ClassDef):
                    missing.add(n)
                    continue
                defs[id(d)] = d
                todo.extend(_free_names(d) if not isinstance(d, ast.ClassDef) else _class_free(d))
            else:
                missing.add(n)
        order = {id(s): i for i, s in enumerate(self.defs.values())}
        return list(imports.values()), sorted(defs.values(), key=lambda d: order.get(id(d), 0)), qual, missing


def _class_free(c: ast.ClassDef) -> set[str]:
    names = set()
    for b in c.bases + c.keywords:
        names |= _loaded_names(b)
    for stmt in c.body:
        names |= _free_names(stmt)
    return names - {"self", "cls", "super", "__class__"} - BUILTINS


def _is_test_class(node: ast.AST) -> bool:
    if not isinstance(node, ast.ClassDef):
        return False
    for b in node.bases:
        s = ast.unparse(b)
        if s.endswith("TestCase") or s.endswith("TestBase"):
            return True
    return any(isinstance(s, ast.FunctionDef) and s.name.startswith("test") for s in node.body)


# ------------------------------------------------------------------------------------- fixtures

FIXTURE_SKIP = {"setUp", "tearDown", "setUpClass", "tearDownClass", "run", "id", "subTest", "addCleanup"}


class _SelfRewrite(ast.NodeTransformer):
    """``self.x`` and ``cls.x`` become the local name ``_qd_self_x``."""

    def __init__(self, receivers: set[str]) -> None:
        self.receivers = receivers

    def visit_Attribute(self, node: ast.Attribute):
        if isinstance(node.value, ast.Name) and node.value.id in self.receivers:
            return ast.copy_location(ast.Name(f"_qd_self_{node.attr}", node.ctx), node)
        return self.generic_visit(node)


def _drop_super_and_cleanup(stmts: list[ast.stmt]) -> list[ast.stmt]:
    out = []
    for s in stmts:
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call):
            f = s.value.func
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Call) and \
                    isinstance(f.value.func, ast.Name) and f.value.func.id == "super":
                continue
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "self" and \
                    f.attr in ("addCleanup", "enterContext"):
                continue
        out.append(s)
    return out


def _mro(cls: ast.ClassDef, classes: dict) -> list[ast.ClassDef]:
    """The class and its bases defined in the same module, base first."""
    out: list[ast.ClassDef] = []
    for b in cls.bases:
        if isinstance(b, ast.Name) and b.id in classes and classes[b.id] is not cls:
            for c in _mro(classes[b.id], classes):
                if c not in out:
                    out.append(c)
    out.append(cls)
    return out


def _inline_fixture(cls: ast.ClassDef, classes: dict, body: list[ast.stmt], strip: "_Strip") -> list | None:
    """Inline class attributes, setUp and helper methods into a test body. Returns None when impossible."""
    import copy
    attrs: dict[str, ast.stmt] = {}
    methods: dict[str, ast.FunctionDef] = {}
    setups: list[ast.stmt] = []
    for c in _mro(cls, classes):
        for node in c.body:
            if isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
                for t in node.targets:
                    attrs[t.id] = node
            elif isinstance(node, ast.FunctionDef):
                if node.name == "setUp":
                    setups = [copy.deepcopy(s) for s in node.body]       # the most derived setUp wins
                elif not node.name.startswith("test") and node.name not in FIXTURE_SKIP:
                    methods[node.name] = node
    setup_body = _flatten([strip.visit(s) for s in _drop_super_and_cleanup(setups)])
    rw = _SelfRewrite({"self", "cls"})
    head: list[ast.stmt] = []
    for name, node in attrs.items():
        a = copy.deepcopy(node)
        a.targets = [ast.Name(f"_qd_self_{t.id}", ast.Store()) for t in a.targets]
        if not _uses_self(a):
            head.append(a)
    main = [rw.visit(s) for s in setup_body + list(body)]
    text_names = {n.id for s in main for n in ast.walk(s) if isinstance(n, ast.Name)}
    needed, todo = [], [m for m in methods if f"_qd_self_{m}" in text_names]
    seen: set[str] = set()
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.add(m)
        fn = copy.deepcopy(methods[m])
        decos = _decorator_names(fn)
        if fn.args.args and fn.args.args[0].arg in ("self", "cls") and "staticmethod" not in decos:
            fn.args.args = fn.args.args[1:]
        fn.decorator_list = []
        fn.name = f"_qd_self_{m}"
        fn.body = _flatten([strip.visit(s) for s in _drop_super_and_cleanup(fn.body)]) or [ast.Pass()]
        fn = rw.visit(fn)
        needed.append(fn)
        inner = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
        todo.extend(x for x in methods if f"_qd_self_{x}" in inner and x not in seen)
    out = head + needed + main
    probe = ast.Module(body=out, type_ignores=[])
    if _uses_self(probe):
        return None
    return out


def _flatten(items: list) -> list[ast.stmt]:
    out: list[ast.stmt] = []
    for s in items:
        if s is None:
            continue
        out.extend(s if isinstance(s, list) else [s])
    return out


# ------------------------------------------------------------------------------------- parameters

MAX_VARIANTS = 4


def _param_variants(fn: ast.FunctionDef) -> list[tuple[str, list[ast.stmt]]] | None:
    """For a ddt-parameterised test, up to MAX_VARIANTS (suffix, assignments) pairs that bind the test's
    parameters to its data. None when the data cannot be read statically."""
    import itertools
    params = [a.arg for a in fn.args.args[1:]]
    if not params or fn.args.vararg or fn.args.kwarg:
        return None
    defaults = dict(zip(params[len(params) - len(fn.args.defaults):], fn.args.defaults)) if fn.args.defaults else {}
    data, unpack, combos = None, False, None
    for d in fn.decorator_list:
        t = d.func if isinstance(d, ast.Call) else d
        nm = t.attr if isinstance(t, ast.Attribute) else getattr(t, "id", None)
        if nm == "unpack":
            unpack = True
        elif nm == "data" and isinstance(d, ast.Call):
            data = list(d.args)
        elif nm == "idata" and isinstance(d, ast.Call) and d.args and isinstance(d.args[0], (ast.List, ast.Tuple)):
            data = list(d.args[0].elts)
        elif nm == "combine" and isinstance(d, ast.Call):
            keys, lists = [], []
            for kw in d.keywords:
                if not isinstance(kw.value, (ast.List, ast.Tuple)):
                    return None
                keys.append(kw.arg)
                lists.append(kw.value.elts)
            combos = [dict(zip(keys, vals)) for vals in itertools.islice(itertools.product(*lists), MAX_VARIANTS)]
    out = []
    if combos is not None:
        rows = combos
    elif data is not None:
        rows = []
        for datum in data[:MAX_VARIANTS]:
            if unpack and isinstance(datum, (ast.Tuple, ast.List)):
                rows.append(dict(zip(params, datum.elts)))
            elif unpack and isinstance(datum, ast.Dict):
                rows.append({k.value: v for k, v in zip(datum.keys, datum.values) if isinstance(k, ast.Constant)})
            elif not unpack and len(params) >= 1:
                rows.append({params[0]: datum})
            else:
                return None
    else:
        return None
    for k, row in enumerate(rows):
        row = {**defaults, **row}
        if set(params) - set(row):
            return None
        pre = [ast.Assign([ast.Name(p, ast.Store())], row[p]) for p in params]
        ast.fix_missing_locations(ast.Module(body=pre, type_ignores=[]))
        out.append((f"[{k}]", pre))
    return out or None


# ------------------------------------------------------------------------------------- extraction

def _attribute_calls(node: ast.AST) -> set[str]:
    return {n.func.attr for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}


def extract_source(source: str, rel_path: str, *, exclude_tests: Iterable[tuple[str, str]] = (),
                   soft_asserts: bool = False, inline_fixtures: bool = False,
                   expand_params: bool = False) -> tuple[list[Seed], Counter]:
    drops: Counter = Counter()
    excluded = set(exclude_tests)
    try:
        tree = ast.parse(source)
    except SyntaxError:
        drops["file does not parse"] += 1
        return [], drops
    mod = _Module(tree)
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    seeds: list[Seed] = []
    for cls in tree.body:
        if not _is_test_class(cls):
            continue
        for fn in cls.body:
            if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith("test"):
                continue
            if (rel_path, fn.name) in excluded:
                drops["withheld by leakage rule"] += 1
                continue
            decs = _decorator_names(fn)
            if decs & SKIP_DECORATORS:
                drops["skipped"] += 1
                continue
            if decs & PARAM_DECORATORS or len(fn.args.args) > 1 or fn.args.vararg or fn.args.kwarg:
                variants = _param_variants(fn) if expand_params else None
                if not variants:
                    drops["parameterised"] += 1
                    continue
            else:
                variants = [("", [])]
            for suffix, pre in variants:
                strip = _Strip(soft=soft_asserts)
                body_mod = ast.Module(body=[strip.visit(ast.parse(ast.unparse(s)).body[0]) for s in pre + list(fn.body)],
                                      type_ignores=[])
                flat: list[ast.stmt] = []
                for s in body_mod.body:
                    if s is None:
                        continue
                    flat.extend(s if isinstance(s, list) else [s])
                body_mod.body = flat or [ast.Pass()]
                ast.fix_missing_locations(body_mod)
                inlined = False
                if _uses_self(body_mod) and inline_fixtures:
                    new_body = _inline_fixture(cls, classes, body_mod.body, strip)
                    if new_body is not None:
                        body_mod.body = new_body
                        ast.fix_missing_locations(body_mod)
                        inlined = True
                if _uses_self(body_mod) or "super" in _loaded_names(body_mod):
                    drops["uses self (fixture or helper)"] += 1
                    continue
                fn_node = ast.FunctionDef(name="_seed", args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[],
                                                                           kw_defaults=[], defaults=[]),
                                          body=body_mod.body, decorator_list=[], returns=None, type_comment=None)
                free = {n for n in _free_names(ast.Module(body=[fn_node], type_ignores=[])) - {"_seed"}
                        if not n.startswith("_qd_") or n.startswith("_qd_self_")}
                imports, defs, qual, missing = mod.resolve(free)
                if missing:
                    drops["unresolved name"] += 1
                    continue
                if not qual:
                    drops["no Qiskit name"] += 1
                    continue
                if all(isinstance(s, ast.Pass) for s in body_mod.body):
                    drops["empty after stripping"] += 1
                    continue
                prog = ast.Module(body=[*imports, *defs, fn_node,
                                        ast.Expr(ast.Call(func=ast.Name("_seed", ast.Load()), args=[], keywords=[]))],
                                  type_ignores=[])
                ast.fix_missing_locations(prog)
                code = ast.unparse(prog) + "\n"
                if strip.soft_asserts:
                    code = SOFT_PRELUDE + code
                short = {q.rsplit(".", 1)[-1] for q in qual}
                compiler = any(q.startswith(COMPILER_MODULES) for q in qual) or bool(short & COMPILER_NAMES)
                sid = f"{rel_path}::{cls.name}::{fn.name}{suffix}"
                seeds.append(Seed(sid, rel_path, cls.name, fn.name + suffix, code, sorted(qual),
                                  sorted(_attribute_calls(fn_node)), compiler, strip.asserts, strip.raises,
                                  strip.soft_asserts, hashlib.sha256(code.encode()).hexdigest()))
                drops["kept"] += 1
                if inlined:
                    drops["kept with fixture inlined"] += 1
                if suffix:
                    drops["kept from parameterised test"] += 1
    return seeds, drops


def extract_tree(root: str | Path, *, sub: str = "test/python", exclude_files: Iterable[str] = (),
                 exclude_tests: Iterable[tuple[str, str]] = (),
                 include_dirs: Iterable[str] | None = COMPILATION_TEST_DIRS,
                 soft_asserts: bool = False, inline_fixtures: bool = False,
                 expand_params: bool = False) -> tuple[list[Seed], Counter]:
    """Extract seeds from ``root/sub``. ``include_dirs`` limits extraction to these first-level folders of
    ``sub`` (default: compilation-related folders; None for all)."""
    root = Path(root)
    keep = None if include_dirs is None else set(include_dirs)
    skip_files = set(exclude_files)
    ex = set(exclude_tests)
    seeds: list[Seed] = []
    drops: Counter = Counter()
    for p in sorted((root / sub).rglob("test_*.py")):
        rel = p.relative_to(root).as_posix()
        first = p.relative_to(root / sub).parts[0]
        if keep is not None and first not in keep:
            continue
        if rel in skip_files:
            drops["file withheld by leakage rule"] += 1
            continue
        s, d = extract_source(p.read_text(encoding="utf-8", errors="replace"), rel, exclude_tests=ex,
                              soft_asserts=soft_asserts, inline_fixtures=inline_fixtures,
                              expand_params=expand_params)
        seeds.extend(s)
        drops.update(d)
    return seeds, drops


def write_seeds(seeds: list[Seed], drops: Counter, out: str | Path, *, source_ref: str) -> dict:
    out = Path(out)
    lines = [json.dumps(s.to_json(), sort_keys=True) for s in seeds]
    out.write_text("\n".join(lines) + "\n")
    manifest = {"source_ref": source_ref, "seeds": len(seeds), "compiler_seeds": sum(s.compiler for s in seeds),
                "drops": dict(sorted(drops.items())),
                "sha256": hashlib.sha256(out.read_bytes()).hexdigest()}
    out.with_suffix(".manifest.json").write_text(json.dumps(manifest, indent=1))
    return manifest

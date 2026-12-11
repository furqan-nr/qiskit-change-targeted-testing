import json

from qdiscover.compare import compare_row, stable_calls
from qdiscover.execute import run_batch
from qdiscover.generate import OPERATORS, mutate
from qdiscover.overlay import make_overlay, python_of

SEED = '''from qiskit import QuantumCircuit, transpile

def _seed():
    qc = QuantumCircuit(3)
    qc.h(0)
    qc.rz(0.3, 1)
    qc.cx(0, 2)
    out = transpile(qc, basis_gates=['cx', 'rz', 'sx', 'x'], optimization_level=1)
_seed()
'''


def test_mutants_are_reproducible_and_valid_python():
    a = mutate("s", SEED, 7)
    b = mutate("s", SEED, 7)
    assert a.code == b.code and a.operators == b.operators
    compile(a.code, "m", "exec")
    kinds = {o.split(":")[0] for k in range(60) for o in mutate("s", SEED, k).operators}
    assert kinds == set(OPERATORS)


def test_mutants_run():
    progs = [{"name": str(k), "code": mutate("s", SEED, k).code} for k in range(12)]
    rows, _ = run_batch(progs)
    assert sum(r["status"] == "ok" for r in rows) >= 8


def _row(status="ok", out="a", sem="pass"):
    return {"status": status, "calls": [{"entry": "transpile", "object": None,
                                         "output": {"parts": {"ops": out}, "failed": {}},
                                         "checks": {"semantic": [sem, ""]}}], "asserts": []}


def test_compare_rules():
    clean = _row()
    st = stable_calls(clean, _row())
    assert compare_row(clean, _row(), st)["alarms"] == []
    r = compare_row(clean, _row(out="b"), st)
    assert r["exposed"] and not r["alarms"]
    r = compare_row(clean, _row(out="b", sem="fail"), st)
    assert [a["oracle"] for a in r["alarms"]] == ["semantic"]
    r = compare_row(clean, {"status": "error", "exc_type": "ValueError", "calls": []}, st)
    assert [a["oracle"] for a in r["alarms"]] == ["crash"]
    assert compare_row(clean, _row(sem="fail"), stable_calls(clean, _row(out="z")))["alarms"] == []
    assert stable_calls(clean, {"status": "error", "calls": []}) is None


def test_null_overlay_behaves_like_base(tmp_path):
    import sys
    from pathlib import Path
    base = Path(sys.executable).parent.parent
    rec = make_overlay(base, tmp_path / "ov")
    assert not rec["reverted"]
    rows, _ = run_batch([{"name": "x", "code": SEED}], python=python_of(tmp_path / "ov"))
    rows0, _ = run_batch([{"name": "x", "code": SEED}])
    assert compare_row(rows0[0], rows[0], stable_calls(rows0[0], rows0[0])) == {"alarms": [], "exposed": False}


def test_input_transplant(tmp_path):
    from qdiscover.generate import transplant
    donor = ("from qiskit import QuantumCircuit, transpile\nqc = QuantumCircuit(2)\nqc.h(0)\nqc.cx(0, 1)\n"
             "transpile(qc, basis_gates=['cx', 'rz', 'sx'])\n")
    rows, _ = run_batch([{"name": "d", "code": donor}], record_inputs=str(tmp_path))
    pool = [(p.stem, p.read_bytes()) for p in tmp_path.glob("*.qpy")]
    assert len(pool) == 1 and pool[0][0].startswith("2_")
    m = transplant("s", SEED, pool, 0)
    assert m.operators[0].startswith("transplant:")
    r = run_batch([{"name": "t", "code": m.code}])[0][0]
    assert r["status"] == "ok" and r["calls"][0]["input"] != rows[0]["calls"][0]["output"]

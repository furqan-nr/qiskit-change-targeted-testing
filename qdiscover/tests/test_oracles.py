import random

from qiskit import QuantumCircuit, transpile
from qiskit.circuit import Parameter
from qiskit.circuit.library import CXGate, RZGate, SXGate, XGate
from qiskit.transpiler import CouplingMap, PassManager, Target
from qiskit.transpiler.passes import SabreLayout, SabreSwap
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager

from qdiscover.metamorphic import mr_bind_order, mr_inverse_pair, mr_pass_manager_reuse, mr_register_rename
from qdiscover.oracles import Outcome, crash_oracle, hang_oracle, semantic_equivalence, target_conformance
from qdiscover.verdict import Verdict

BASIS = ["cx", "rz", "sx", "x"]
LINE = CouplingMap.from_line(6)


def ghz_far():
    qc = QuantumCircuit(3, 3)
    qc.h(0)
    qc.cx(0, 2)
    qc.cx(2, 1)
    qc.t(1)
    qc.measure([0, 1, 2], [0, 1, 2])
    return qc


def compile_line(qc, seed=3):
    return transpile(qc, coupling_map=LINE, basis_gates=BASIS, seed_transpiler=seed, optimization_level=1)


def test_semantic_pass_with_layout_ancillas_and_measurements():
    qc = ghz_far()
    out = compile_line(qc)
    assert out.num_qubits == 6
    r = semantic_equivalence(qc, out)
    assert r.verdict is Verdict.PASS, r


def test_semantic_routing_with_permutation():
    qc = QuantumCircuit(4)
    for a, b in [(0, 3), (1, 2), (3, 1), (0, 2)]:
        qc.cx(a, b)
        qc.rz(0.3, b)
    out = transpile(qc, coupling_map=CouplingMap.from_line(4), basis_gates=BASIS, seed_transpiler=5,
                    optimization_level=0, initial_layout=[0, 1, 2, 3])
    assert semantic_equivalence(qc, out).verdict is Verdict.PASS


def test_semantic_detects_a_wrong_gate():
    qc = ghz_far()
    out = compile_line(qc)
    bad = out.copy_empty_like()
    done = False
    for ins in out.data:
        if not done and ins.operation.name == "rz":
            bad.append(RZGate(float(ins.operation.params[0]) + 0.5), ins.qubits)
            done = True
        else:
            bad.append(ins)
    assert done
    assert semantic_equivalence(qc, bad).verdict is Verdict.FAIL


def test_semantic_detects_wrong_measurement_wiring():
    qc = ghz_far()
    out = compile_line(qc)
    bad = out.copy_empty_like()
    for ins in out.data:
        if ins.operation.name == "measure":
            c = out.find_bit(ins.clbits[0]).index
            bad.append(ins.operation, ins.qubits, [bad.clbits[(c + 1) % 3]])
        else:
            bad.append(ins)
    r = semantic_equivalence(qc, bad)
    assert r.verdict is Verdict.FAIL and "measurement" in r.reason


def test_semantic_unassessable_cases():
    t = Parameter("t")
    p = QuantumCircuit(1)
    p.rz(t, 0)
    assert semantic_equivalence(p, p).verdict is Verdict.UNASSESSABLE
    d = QuantumCircuit(2, 1)
    d.h(0)
    d.measure(0, 0)
    with d.if_test((d.clbits[0], 1)):
        d.x(1)
    assert semantic_equivalence(d, d).verdict is Verdict.UNASSESSABLE
    m = QuantumCircuit(1, 1)
    m.measure(0, 0)
    m.x(0)
    assert semantic_equivalence(m, m).verdict is Verdict.UNASSESSABLE
    w = QuantumCircuit(13)
    w.h(range(13))
    assert semantic_equivalence(w, w).verdict is Verdict.UNASSESSABLE


def test_conformance():
    qc = ghz_far()
    out = compile_line(qc)
    assert target_conformance(out, coupling_map=LINE, basis_gates=BASIS).verdict is Verdict.PASS
    bad = out.copy()
    bad.cx(0, 5)
    bad.h(1)
    r = target_conformance(bad, coupling_map=LINE, basis_gates=BASIS)
    assert r.verdict is Verdict.FAIL and len(r.detail["violations"]) == 2
    target = Target.from_configuration(basis_gates=BASIS + ["measure"], num_qubits=6, coupling_map=LINE)
    out2 = transpile(qc, target=target, seed_transpiler=1)
    assert target_conformance(out2, target=target).verdict is Verdict.PASS
    out2.h(0)
    assert target_conformance(out2, target=target).verdict is Verdict.FAIL


def test_crash_and_hang():
    ok = Outcome("ok", wall_s=0.1)
    err = Outcome("error", "PanicException", "boom", "crates:1:f")
    bad_clean = Outcome("error", "ValueError")
    assert crash_oracle(ok, ok).verdict is Verdict.PASS
    assert crash_oracle(ok, err).verdict is Verdict.FAIL
    assert crash_oracle(bad_clean, err).verdict is Verdict.UNASSESSABLE
    assert hang_oracle(ok, Outcome("hang"), 120).verdict is Verdict.FAIL
    assert crash_oracle(ok, Outcome("hang")).verdict is Verdict.PASS


def test_metamorphic_relations_hold_on_clean_qiskit():
    qc = ghz_far()
    assert mr_inverse_pair(qc, compile_line, rng=random.Random(1)).verdict is Verdict.PASS
    assert mr_register_rename(qc, compile_line).verdict is Verdict.PASS
    a, b = Parameter("a"), Parameter("b")
    p = QuantumCircuit(3)
    p.h(0)
    p.rz(a, 0)
    p.cx(0, 2)
    p.rz(a + b, 2)
    p.cx(2, 1)
    assert mr_bind_order(p, {a: 0.4, b: -1.1}, compile_line).verdict is Verdict.PASS
    pm = generate_preset_pass_manager(2, coupling_map=LINE, basis_gates=BASIS, seed_transpiler=7)
    other = QuantumCircuit(5)
    other.cx(0, 4)
    other.cx(1, 3)
    assert mr_pass_manager_reuse(pm, qc, other).verdict is Verdict.PASS


def test_inverse_pair_detects_a_broken_compiler():
    qc = ghz_far()

    def broken(c):
        out = compile_line(c)
        out.data.pop(0) if out.data and out.data[0].operation.name != "measure" else None
        return out
    r = mr_inverse_pair(qc, broken, rng=random.Random(2))
    assert r.verdict is Verdict.FAIL

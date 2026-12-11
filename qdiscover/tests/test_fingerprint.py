import math

import pytest
from qiskit import QuantumCircuit, transpile
from qiskit.circuit import Gate, Parameter
from qiskit.transpiler import CouplingMap, Layout

from qdiscover.fingerprint import Fingerprint, compare, fingerprint
from qdiscover.verdict import Verdict
from legacy import legacy_fingerprint, legacy_worker_fp


def _measure(clbit):
    qc = QuantumCircuit(1, 2)
    qc.h(0)
    qc.measure(0, clbit)
    return qc


def test_f02_classical_argument_is_seen():
    a, b = _measure(0), _measure(1)
    assert legacy_fingerprint(a) == legacy_fingerprint(b)          # the blind spot
    r = compare(fingerprint(a), fingerprint(b))
    assert r.verdict is Verdict.FAIL and "ops" in r.detail["differ"]


def _custom(theta):
    d = QuantumCircuit(1)
    d.rx(theta, 0)
    g = Gate("mygate", 1, [])
    g.definition = d
    qc = QuantumCircuit(1)
    qc.append(g, [0])
    return qc


def test_f02_same_named_custom_gates_differ():
    a, b = _custom(0.1), _custom(0.2)
    assert legacy_fingerprint(a) == legacy_fingerprint(b)          # the blind spot
    r = compare(fingerprint(a), fingerprint(b))
    assert r.verdict is Verdict.FAIL and "definitions" in r.detail["differ"]


def test_same_custom_gate_is_equal():
    assert compare(fingerprint(_custom(0.1)), fingerprint(_custom(0.1))).verdict is Verdict.PASS


class _Odd:
    """An operation without params and without a canonical form."""
    name = "odd"
    num_qubits = 1
    num_clbits = 0


def test_f01_failed_fingerprints_are_never_equal():
    a = Fingerprint({"header": "x"}, {"ops": "Unencodable: odd"})
    b = Fingerprint({"header": "x"}, {"ops": "Unencodable: odd"})
    r = compare(a, b)
    assert r.verdict is Verdict.UNASSESSABLE
    assert a.digest is None


def test_f01_legacy_label_compares_equal():
    class Res:
        global_phase = 0.0
        data = [type("I", (), {"operation": _Odd(), "qubits": []})()]

        def find_bit(self, q):
            raise AssertionError
    assert legacy_worker_fp(Res()) == legacy_worker_fp(Res())       # the blind spot: two labels are equal


def test_failure_does_not_hide_a_difference_elsewhere():
    a = Fingerprint({"header": "x", "layout": "1"}, {"ops": "e"})
    b = Fingerprint({"header": "y", "layout": "1"}, {"ops": "e"})
    r = compare(a, b)
    assert r.verdict is Verdict.FAIL and r.detail["differ"] == ["header"] and r.detail["unassessable"] == ["ops"]


def test_clifford_operation_is_encoded():
    from qiskit.quantum_info import Clifford
    c = QuantumCircuit(2)
    c.h(0)
    c.cx(0, 1)
    qc = QuantumCircuit(2)
    qc.append(Clifford(c), [0, 1])
    fp = fingerprint(qc)
    assert fp.complete, fp.failed
    c2 = QuantumCircuit(2)
    c2.h(1)
    c2.cx(1, 0)
    qc2 = QuantumCircuit(2)
    qc2.append(Clifford(c2), [0, 1])
    assert compare(fp, fingerprint(qc2)).verdict is Verdict.FAIL


def test_parameters_and_phase():
    t = Parameter("t")
    a = QuantumCircuit(1, global_phase=2 * math.pi)
    a.rz(t, 0)
    b = QuantumCircuit(1)
    b.rz(t, 0)
    assert compare(fingerprint(a), fingerprint(b)).verdict is Verdict.PASS
    c = QuantumCircuit(1)
    c.rz(2 * t, 0)
    assert compare(fingerprint(a), fingerprint(c)).verdict is Verdict.FAIL


def test_control_flow_and_condition_bits():
    def make(bit):
        qc = QuantumCircuit(2, 2)
        qc.h(0)
        qc.measure(0, 0)
        with qc.if_test((qc.clbits[bit], 1)):
            qc.x(1)
        return qc
    assert compare(fingerprint(make(0)), fingerprint(make(0))).verdict is Verdict.PASS
    assert compare(fingerprint(make(0)), fingerprint(make(1))).verdict is Verdict.FAIL


def test_ctrl_state_is_seen():
    from qiskit.circuit.library import XGate
    a = QuantumCircuit(3)
    a.append(XGate().control(2, ctrl_state=1), [0, 1, 2])
    b = QuantumCircuit(3)
    b.append(XGate().control(2, ctrl_state=2), [0, 1, 2])
    assert compare(fingerprint(a), fingerprint(b)).verdict is Verdict.FAIL


def test_transpile_is_deterministic_and_layout_is_seen():
    qc = QuantumCircuit(3)
    qc.h(0)
    qc.cx(0, 2)
    qc.cx(1, 2)
    cm = CouplingMap.from_line(5)
    a = transpile(qc, coupling_map=cm, basis_gates=["cx", "rz", "sx", "x"], seed_transpiler=1, optimization_level=1)
    b = transpile(qc, coupling_map=cm, basis_gates=["cx", "rz", "sx", "x"], seed_transpiler=1, optimization_level=1)
    assert compare(fingerprint(a), fingerprint(b)).verdict is Verdict.PASS
    c = transpile(qc, coupling_map=cm, basis_gates=["cx", "rz", "sx", "x"], initial_layout=[4, 3, 2],
                  seed_transpiler=1, optimization_level=1)
    assert compare(fingerprint(a), fingerprint(c)).verdict is Verdict.FAIL


def test_property_set_parts():
    qc = QuantumCircuit(2)
    l1 = Layout({qc.qubits[0]: 0, qc.qubits[1]: 1})
    l2 = Layout({qc.qubits[0]: 1, qc.qubits[1]: 0})
    a = fingerprint(qc, {"layout": l1, "n": 3})
    b = fingerprint(qc, {"layout": l2, "n": 3})
    r = compare(a, b)
    assert r.verdict is Verdict.FAIL and r.detail["differ"] == ["ps:layout"]
    c = fingerprint(qc, {"layout": l1, "n": 3, "junk": object()})
    assert "ps:junk" in c.failed
    assert compare(a, fingerprint(qc, {"layout": l1, "n": 3})).verdict is Verdict.PASS


def test_json_round_trip():
    fp = fingerprint(_measure(1))
    assert Fingerprint.from_json(fp.to_json()) == fp

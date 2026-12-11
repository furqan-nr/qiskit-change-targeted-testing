import sys

from qdiscover.execute import run_program
from qdiscover.fingerprint import Fingerprint, compare

PRE = "from qiskit import QuantumCircuit, transpile\n"


def test_ok_with_outputs_and_calls():
    o = run_program(PRE + "qc = QuantumCircuit(2, 2)\nqc.h(0)\nqc.cx(0, 1)\nqc.measure([0, 1], [0, 1])\n"
                    "out = transpile(qc, basis_gates=['cx', 'rz', 'sx'], optimization_level=1)\n"
                    "OUTPUTS = {'out': out}\n")
    assert o.status == "ok", o
    assert Fingerprint.from_json(o.outputs["out"]).complete
    assert [c["entry"] for c in o.calls] == ["transpile"]          # nested pass-manager calls are not recorded
    assert compare(Fingerprint.from_json(o.calls[0]["output"]), Fingerprint.from_json(o.outputs["out"])).verdict.value == "pass"
    assert o.cpu_s > 0.1                                           # includes interpreter start and imports


def test_transformation_stage():
    o = run_program(PRE + "qc = QuantumCircuit(3)\nqc.ccx(0, 1, 2)\n"
                    "transpile(qc, coupling_map=[[0, 1]], optimization_level=0)\n")
    assert o.status == "error" and o.stage == "transformation", o
    assert o.frame and o.frame.startswith("qiskit/")


def test_construction_stage():
    o = run_program(PRE + "qc = QuantumCircuit(1)\nqc.cx(0, 1)\n")
    assert o.status == "error" and o.stage == "construction"


def test_standalone_pass_is_recorded():
    o = run_program("from qiskit import QuantumCircuit\nfrom qiskit.transpiler.passes import Optimize1qGatesDecomposition\n"
                    "qc = QuantumCircuit(1)\nqc.h(0)\nqc.h(0)\nout = Optimize1qGatesDecomposition(['rz','sx'])(qc)\n")
    assert o.status == "ok" and o.calls[0]["entry"] == "pass.__call__"


def test_hang_and_died():
    assert run_program("while True:\n    pass\n", timeout_s=2, instrument=False).status == "hang"
    o = run_program("import os\nos.abort()\n", instrument=False)
    assert o.status == "died"


def test_thread_environment_is_set_before_import():
    o = run_program("import os\nassert os.environ['RAYON_NUM_THREADS'] == '1'\n", instrument=False)
    assert o.status == "ok"


def test_dag_level_pass_run_is_recorded():
    o = run_program("from qiskit import QuantumCircuit\nfrom qiskit.converters import circuit_to_dag\n"
                    "from qiskit.transpiler.passes import RemoveBarriers\n"
                    "qc = QuantumCircuit(1)\nqc.barrier()\nRemoveBarriers().run(circuit_to_dag(qc))\n")
    assert o.status == "ok"
    assert [(c["entry"], c.get("object")) for c in o.calls] == [("pass.run", "RemoveBarriers")]
    assert o.calls[0]["input"]["parts"]


def test_batch_resumes_after_hang_and_death():
    from qdiscover.execute import run_batch
    progs = [{"name": "a", "code": "x = 1\n"},
             {"name": "hang", "code": "while True:\n    pass\n"},
             {"name": "b", "code": "from qiskit import QuantumCircuit\nQuantumCircuit(2).cx(0, 1)\n"},
             {"name": "die", "code": "import os\nos.abort()\n"},
             {"name": "c", "code": "raise ValueError('x')\n"}]
    rows, tot = run_batch(progs, timeout_s=3)
    assert [r["name"] for r in rows] == ["a", "hang", "b", "die", "c"]
    assert [r["status"] for r in rows] == ["ok", "hang", "ok", "died", "error"]
    assert tot["processes"] == 3 and tot["cpu_s"] > 0


def test_in_run_semantic_and_reuse_checks():
    from qdiscover.execute import run_batch
    code = ("from qiskit import QuantumCircuit\nfrom qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager\n"
            "qc = QuantumCircuit(3)\nqc.h(0)\nqc.cx(0, 2)\nqc.t(2)\n"
            "pm = generate_preset_pass_manager(2, basis_gates=['cx','rz','sx','x'], coupling_map=[[0,1],[1,2]], seed_transpiler=1)\n"
            "pm.run(qc)\n")
    rows, _ = run_batch([{"name": "p", "code": code}], checks=("semantic", "reuse"))
    call = rows[0]["calls"][0]
    assert call["entry"] == "passmanager.run"
    assert call["checks"]["semantic"][0] == "pass" and call["checks"]["reuse"][0] == "pass"


def test_unseeded_randomness_is_reproducible():
    from qdiscover.execute import run_batch
    code = ("import numpy as np, random\n"
            "raise ValueError(repr((float(np.random.default_rng().random()), random.random(), "
            "float(np.random.random()))))\n")
    a = run_batch([{"name": "r", "code": code}])[0][0]
    b = run_batch([{"name": "r", "code": code}])[0][0]
    assert a["exc_type"] == "ValueError" and a["message"] == b["message"]


def test_parameter_contract_check():
    from qdiscover.execute import run_batch
    code = ("from qiskit import QuantumCircuit, transpile\nfrom qiskit.circuit import Parameter\n"
            "from qiskit.circuit.library import RXGate\n"
            "p = Parameter('p')\nqc = QuantumCircuit(3)\nqc.append(RXGate(p).control(2), [0, 1, 2])\n"
            "transpile(qc, basis_gates=['cx', 'rz', 'sx', 'x'])\n")
    r = run_batch([{"name": "p", "code": code}], checks=("params",))[0][0]
    assert r["calls"][0]["checks"]["params"] == ["pass", ""]

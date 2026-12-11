from qdiscover.execute import run_program
from qdiscover.seeds import extract_source

SRC = '''
import math
from ddt import ddt, data
from test import QiskitTestCase
from qiskit import QuantumCircuit, transpile
from qiskit.transpiler.passes import RemoveBarriers

ANGLE = math.pi / 4

def helper(n):
    qc = QuantumCircuit(n)
    qc.barrier()
    return qc

@ddt
class TestThing(QiskitTestCase):
    def setUp(self):
        super().setUp()
        self.qc = QuantumCircuit(1)

    def test_plain(self):
        qc = helper(2)
        qc.rz(ANGLE, 0)
        with self.subTest("x"):
            out = RemoveBarriers()(qc)
        self.assertEqual(len(out.data), 1)
        with self.assertRaises(ValueError):
            qc.rz(0.1, 5)

    def test_fixture(self):
        out = transpile(self.qc)

    @data(1, 2)
    def test_param(self, n):
        transpile(QuantumCircuit(n))

    def test_unresolved(self):
        transpile(MISSING)

    def test_no_qiskit(self):
        x = math.sqrt(2)
'''


def test_extraction_rules():
    seeds, drops = extract_source(SRC, "test/python/x/test_thing.py")
    assert [s.test_name for s in seeds] == ["test_plain"]
    assert drops == {"kept": 1, "uses self (fixture or helper)": 1, "parameterised": 1, "unresolved name": 1,
                     "no Qiskit name": 1}
    s = seeds[0]
    assert s.asserts_removed == 1 and s.raises_blocks_removed == 1 and s.compiler
    assert "self" not in s.code and "ddt" not in s.code and "QiskitTestCase" not in s.code
    assert "def helper" in s.code and "ANGLE = " in s.code
    assert "qiskit.transpiler.passes.RemoveBarriers" in s.qiskit_names
    o = run_program(s.code)
    assert o.status == "ok" and o.calls and o.calls[0]["entry"] == "pass.__call__"


def test_leakage_exclusion():
    seeds, drops = extract_source(SRC, "test/python/x/test_thing.py",
                                  exclude_tests=[("test/python/x/test_thing.py", "test_plain")])
    assert not seeds and drops["withheld by leakage rule"] == 1


def test_soft_assertions_are_recorded():
    from qdiscover.execute import run_batch
    src = '''
from test import QiskitTestCase
from qiskit import QuantumCircuit

class T(QiskitTestCase):
    def test_a(self):
        qc = QuantumCircuit(2)
        qc.h(0)
        self.assertEqual(qc.num_qubits, 2)
        self.assertEqual(qc.size(), 5, msg="wrong")
        self.assertTrue(qc.num_qubits == 2)
'''
    seeds, _ = extract_source(src, "test/python/t/test_a.py", soft_asserts=True)
    assert seeds[0].soft_asserts == 3
    assert run_program(seeds[0].code, instrument=False).status == "ok"     # runs standalone too
    rows, _ = run_batch([{"name": "a", "code": seeds[0].code}])
    assert rows[0]["asserts"] == [["assertEqual", "pass"], ["assertEqual", "fail"], ["assertTrue", "pass"]]


def test_assert_alarm():
    from qdiscover.compare import compare_row, stable_calls
    clean = {"status": "ok", "calls": [], "asserts": [["assertEqual", "pass"], ["assertTrue", "fail"]]}
    fault = {"status": "ok", "calls": [], "asserts": [["assertEqual", "fail"], ["assertTrue", "pass"]]}
    r = compare_row(clean, fault, stable_calls(clean, clean))
    assert [a["oracle"] for a in r["alarms"]] == ["assert"] and r["alarms"][0]["index"] == 0


FIXTURE_SRC = '''
from test import QiskitTestCase
from qiskit import QuantumCircuit, transpile

class Base(QiskitTestCase):
    WIDTH = 2

    def setUp(self):
        super().setUp()
        self.qc = QuantumCircuit(self.WIDTH)
        self.qc.h(0)

    def compile(self, circ):
        return transpile(circ, basis_gates=['rz', 'sx', 'cx'])

class TestUses(Base):
    def test_fixture(self):
        out = self.compile(self.qc)
        self.assertEqual(out.num_qubits, self.WIDTH)

    def test_missing(self):
        self.backend.run(self.qc)
'''


def test_fixture_inlining():
    from qdiscover.execute import run_batch
    seeds, drops = extract_source(FIXTURE_SRC, "test/python/t/test_f.py", soft_asserts=True, inline_fixtures=True)
    assert [s.test_name for s in seeds] == ["test_fixture"]
    assert drops["kept with fixture inlined"] == 1 and drops["unresolved name"] == 1
    code = seeds[0].code
    assert "self" not in code.replace("_qd_self_", "") and "super" not in code
    rows, _ = run_batch([{"name": "f", "code": code}])
    assert rows[0]["status"] == "ok" and rows[0]["asserts"] == [["assertEqual", "pass"]]
    assert rows[0]["calls"][0]["entry"] == "transpile"
    plain, d2 = extract_source(FIXTURE_SRC, "test/python/t/test_f.py")
    assert not plain and d2["uses self (fixture or helper)"] == 2


PARAM_SRC = '''
from ddt import ddt, data, unpack, combine
from test import QiskitTestCase
from qiskit import QuantumCircuit

@ddt
class T(QiskitTestCase):
    @data(1, 2, 3)
    def test_one(self, n):
        QuantumCircuit(n)

    @data((1, 0), (2, 1))
    @unpack
    def test_two(self, n, k):
        QuantumCircuit(n).x(k)

    @combine(a=[1, 2], b=[0, 1, 2])
    def test_combo(self, a, b):
        QuantumCircuit(a + b)
'''


def test_parameter_expansion():
    seeds, drops = extract_source(PARAM_SRC, "test/python/t/test_p.py", expand_params=True)
    assert sorted(s.test_name for s in seeds) == sorted(
        ["test_one[0]", "test_one[1]", "test_one[2]", "test_two[0]", "test_two[1]",
         "test_combo[0]", "test_combo[1]", "test_combo[2]", "test_combo[3]"])
    assert "n = 2" in next(s for s in seeds if s.test_name == "test_one[1]").code
    for s in seeds:
        assert run_program(s.code, instrument=False).status == "ok", s.test_name
    assert extract_source(PARAM_SRC, "test/python/t/test_p.py")[1]["parameterised"] == 3

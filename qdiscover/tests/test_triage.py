from qdiscover.seeds import SOFT_PRELUDE
from qdiscover.triage import minimise, signature, to_pytest

CODE = '''def _seed():
    a = 1
    b = 2
    c = [a, b]
    for i in range(3):
        d = i
        e = d * 2
    boom = 'X'
_seed()
'''


def test_minimise_keeps_only_what_the_failure_needs():
    out, calls = minimise(CODE, lambda src: "boom" in src and "a = 1" in src)
    assert "boom" in out and "a = 1" in out
    assert "b = 2" not in out and "for i" not in out
    assert calls > 0


def test_signature_and_export():
    sig = signature({"oracle": "crash", "exc_type": "ValueError", "frame": "qiskit/x.py:1:f"})
    assert sig == ("crash", "ValueError", "qiskit/x.py:1:f")
    src = to_pytest("mut:abc", SOFT_PRELUDE + 
                    "def _seed():\n    _qd_assert('assertEqual', lambda: ((1, 2), {}))\n_seed()\n",
                    qiskit_version="1.4.6", fault=None, alarm={"oracle": "assert", "kind": "assertEqual"})
    ns = {}
    exec(compile(src, "t", "exec"), ns)
    try:
        ns["test_mut_abc"]()
    except AssertionError:
        pass
    else:
        raise AssertionError("the exported test should fail")


def test_prune_unused():
    from qdiscover.triage import prune_unused
    src = "import math\nimport os\nX = 1\ndef helper():\n    return 2\ndef _seed():\n    return math.pi\n_seed()\n"
    out = prune_unused(src)
    assert "import math" in out and "os" not in out and "helper" not in out and "X = 1" not in out

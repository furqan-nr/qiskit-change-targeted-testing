You are reviewing a change to the Qiskit SDK. The files below are the source files the change touches (Python, or Rust behind Qiskit's Python API), as they were before the change. You do not see the change itself. Your tests must exercise the code through Qiskit's public Python API.

Write between 3 and 6 standalone Python test programs that a careful reviewer would run against these modules. Each program must:

1. Import only `qiskit`, `numpy`, `scipy` and the Python standard library.
2. State laws the module's documentation, signatures or mathematics promise. Examples: an inverse undoes the operation, `power(k)` equals the matrix power, `control()` gives the textbook controlled block for every control state, a definition equals the operation it defines, a serialisation round trip keeps the object, `settings` rebuild an equal object, a seed makes output reproducible, a transpiler pass keeps the circuit's semantics, caches follow mutation.
3. Add edge cases a reviewer would ask about: empty or zero inputs, single elements, open control states, registerless bits, overlapping registers, control flow blocks, parameters bound before and after an operation, negative or out-of-range indices.
4. Check every law with the helper `_chk(fn)`, where `fn` returns True when the law holds. Never use bare `assert`. Put any code that may raise inside `fn`, so one failure does not stop the program.
5. Be deterministic. Fix every seed. Do not depend on timing, the network or files.
6. Finish in under 60 seconds on a laptop.

Begin every program with this exact header:

```python
if '_qd_assert' not in globals():
    def _qd_assert(kind, thunk):
        args, kw = thunk()
        import unittest
        getattr(unittest.TestCase(), kind)(*args, **kw)
import math
import numpy as np
from qiskit import QuantumCircuit, QuantumRegister, ClassicalRegister
from qiskit.quantum_info import Operator


def _chk(fn):
    _qd_assert("assertTrue", lambda: ((bool(fn()),), {}))


def _raises(fn, exc=Exception):
    try:
        fn()
    except exc:
        return True
    return False
```

Return only a JSON Lines block, one object per program, with the keys `name` (short, lowercase, no spaces) and `code` (the full program). Do not explain.

Files:

{FILES}

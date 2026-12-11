"""The R4/R5 fingerprint (cart obsaware.oracles.fingerprint at 198c867), reproduced for the regression tests only,
so the tests can show each blind spot on the old fingerprint and its repair on the new one."""
import hashlib
import math


def legacy_fingerprint(transpiled):
    parts = [f"gp={round(float(transpiled.global_phase) % (2 * math.pi), 10)}"]
    for ins in transpiled.data:
        ps = []
        for p in ins.operation.params:
            try:
                ps.append(f"{float(p):.10f}")
            except (TypeError, ValueError):
                ps.append(str(p))
        qs = [transpiled.find_bit(q).index for q in ins.qubits]
        parts.append(f"{ins.operation.name}({','.join(ps)}){qs}")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def legacy_worker_fp(res):
    """r5/worker5.py: a fingerprint that raises becomes a label."""
    try:
        return legacy_fingerprint(res)
    except Exception as e:  # noqa: BLE001
        return "unfingerprintable:" + type(e).__name__

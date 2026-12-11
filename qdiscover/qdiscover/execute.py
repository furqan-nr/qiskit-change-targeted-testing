"""Run programs in fresh processes of a chosen Python (one Qiskit installation per interpreter).

Cost is the child's total CPU time (user plus system) from process start to exit: interpreter startup,
imports, programs, instrumentation, in-run oracles and fingerprints. This is the one end-to-end cost used for
every arm. Thread settings are applied in the environment before the interpreter starts.

``run_program`` runs one program in its own process. ``run_batch`` runs many programs in one process, which
pays the import once. It watches progress per program: a program that makes no progress within the timeout is
recorded as a hang, a program that kills the interpreter is recorded as died, and the batch resumes in a new
process after it. Alarms found in a batch are confirmed later in a fresh process with ``run_program``.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .oracles import Outcome

CHILD = Path(__file__).with_name("_child.py")
PKG_ROOT = str(Path(__file__).resolve().parent.parent)
DEFAULT_ENV = {"RAYON_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
               "MKL_NUM_THREADS": "1", "QISKIT_PARALLEL": "FALSE", "QISKIT_NUM_PROCS": "1",
               "PYTHONHASHSEED": "0"}


def _spawn(python: str, spec: dict, spec_p: Path, res_p: Path, env: dict | None):
    spec_p.write_text(json.dumps({"pkg_path": PKG_ROOT, **spec}))
    child_env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    child_env.update(DEFAULT_ENV)
    child_env.update(env or {})
    return subprocess.Popen([python, "-I", str(CHILD), str(spec_p), str(res_p)], env=child_env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)


def _reap(proc, *, kill: bool):
    if kill:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    _, status, ru = os.wait4(proc.pid, 0)
    proc.returncode = os.waitstatus_to_exitcode(status)   # reaped by wait4, so Popen must not wait again
    return status, ru.ru_utime + ru.ru_stime


def _poll(proc):
    wpid, status, ru = os.wait4(proc.pid, os.WNOHANG)
    if wpid == proc.pid:
        proc.returncode = os.waitstatus_to_exitcode(status)
        return status, ru.ru_utime + ru.ru_stime
    return None


def run_program(code: str, *, python: str = sys.executable, timeout_s: float = 120.0, instrument: bool = True,
                fingerprints: bool = True, checks: tuple = (), env: dict | None = None,
                name: str = "<program>") -> Outcome:
    with tempfile.TemporaryDirectory(prefix="qd_") as tmp:
        spec_p, res_p = Path(tmp) / "spec.json", Path(tmp) / "result.json"
        t0 = time.monotonic()
        proc = _spawn(python, {"code": code, "instrument": instrument, "fingerprints": fingerprints,
                               "checks": list(checks), "name": name}, spec_p, res_p, env)
        hung = False
        while True:
            done = _poll(proc)
            if done:
                status, cpu = done
                break
            if time.monotonic() - t0 > timeout_s:
                hung = True
                status, cpu = _reap(proc, kill=True)
                break
            time.sleep(0.01)
        wall = time.monotonic() - t0
        if hung:
            return Outcome("hang", message=f"killed after {timeout_s} s", cpu_s=cpu, wall_s=wall)
        if not res_p.exists():
            return Outcome("died", exc_type=f"exit {os.waitstatus_to_exitcode(status)}",
                           message="no result written", cpu_s=cpu, wall_s=wall)
        r = json.loads(res_p.read_text())
    return Outcome(r["status"], r.get("exc_type"), r.get("message", ""), r.get("frame"), r.get("stage"),
                   cpu_s=cpu, wall_s=wall, outputs=r.get("outputs") or {}, calls=r.get("calls") or [])


def run_batch(programs: list[dict], *, python: str = sys.executable, timeout_s: float = 60.0,
              checks: tuple = (), env: dict | None = None, max_batch: int = 200,
              record_inputs: str | None = None) -> tuple[list[dict], dict]:
    """Run ``programs`` (dicts with ``name`` and ``code``). Returns one result row per program, in order, and
    totals ``{"processes", "cpu_s", "wall_s"}`` measured over every child process."""
    rows: list[dict] = []
    totals = {"processes": 0, "cpu_s": 0.0, "wall_s": 0.0}
    i = 0
    with tempfile.TemporaryDirectory(prefix="qdb_") as tmp:
        while i < len(programs):
            chunk = programs[i:i + max_batch]
            spec_p, res_p = Path(tmp) / f"spec{i}.json", Path(tmp) / f"res{i}.jsonl"
            t0 = time.monotonic()
            spec = {"programs": chunk, "checks": list(checks)}
            if record_inputs:
                spec["record_inputs"] = record_inputs
            proc = _spawn(python, spec, spec_p, res_p, env)
            totals["processes"] += 1
            seen, last, fate = 0, time.monotonic(), None
            while True:
                n = _count_lines(res_p)
                if n > seen:
                    seen, last = n, time.monotonic()
                done = _poll(proc)
                if done:
                    status, cpu = done
                    seen = _count_lines(res_p)
                    if seen < len(chunk):
                        fate = ("died", f"exit {os.waitstatus_to_exitcode(status)}")
                    break
                if time.monotonic() - last > timeout_s:
                    status, cpu = _reap(proc, kill=True)
                    seen = _count_lines(res_p)
                    fate = ("hang", f"no progress for {timeout_s} s")
                    break
                time.sleep(0.02)
            totals["cpu_s"] += cpu
            totals["wall_s"] += time.monotonic() - t0
            got = [json.loads(line) for line in res_p.read_text().splitlines()[:seen]] if res_p.exists() else []
            rows.extend(got)
            i += len(got)
            if fate is not None and i < len(programs):
                rows.append({"name": programs[i]["name"], "status": fate[0], "exc_type": fate[1], "calls": []})
                i += 1
    return rows, totals


def _count_lines(p: Path) -> int:
    try:
        with open(p, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        return 0
    return data.count(b"\n")


def outcome_from_row(r: dict) -> Outcome:
    return Outcome(r["status"], r.get("exc_type"), r.get("message", ""), r.get("frame"), r.get("stage"),
                   cpu_s=r.get("program_cpu_s", 0.0), outputs=r.get("outputs") or {}, calls=r.get("calls") or [])

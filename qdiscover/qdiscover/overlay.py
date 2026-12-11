"""Python-only fault installations for development work.

An overlay is a new virtual environment that links every installed package of a clean base environment except
``qiskit``, which it copies. A fault overlay then reverts the fix's changes under ``qiskit/`` in that copy. A
null overlay is the same copy with nothing reverted. It must behave exactly like the base.

This covers faults whose fix changes no Rust code. Faults with Rust changes need full wheel builds
(``builds/`` in furqan-nr/06_r4_repo). Each overlay records the SHA-256 of every file it changed and checks
that the forward patch applies to the result, so the revert is known to be complete.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def _site(venv: Path) -> Path:
    found = sorted(venv.glob("lib/python*/site-packages"))
    if len(found) != 1:
        raise RuntimeError(f"cannot find one site-packages in {venv}")
    return found[0]


def fix_patch(qiskit_repo: str | Path, commit: str) -> str:
    """The fix's diff restricted to qiskit/ (Python package files)."""
    r = subprocess.run(["git", "-C", str(qiskit_repo), "diff", f"{commit}^", commit, "--", "qiskit/"],
                       capture_output=True, text=True, check=True)
    return r.stdout


def make_overlay(base_venv: str | Path, out: str | Path, *, patch: str | None = None) -> dict:
    """Create an overlay environment at ``out``. With ``patch`` the patch is reverted in the copied package."""
    base_venv, out = Path(base_venv), Path(out)
    if out.exists():
        shutil.rmtree(out)
    site = _site(base_venv)
    rel = site.relative_to(base_venv)
    (out / rel).mkdir(parents=True)
    shutil.copy2(base_venv / "pyvenv.cfg", out / "pyvenv.cfg")
    (out / "bin").mkdir()
    real = os.path.realpath(base_venv / "bin" / "python")
    os.symlink(real, out / "bin" / "python")
    for entry in site.iterdir():
        if entry.name == "qiskit":
            shutil.copytree(entry, out / rel / "qiskit", ignore=shutil.ignore_patterns("__pycache__"))
        else:
            os.symlink(entry, out / rel / entry.name)
    record = {"base": str(base_venv), "reverted": bool(patch), "changed": {}}
    if patch:
        with tempfile.NamedTemporaryFile("w", suffix=".diff", delete=False) as f:
            f.write(patch)
            pf = f.name
        try:
            cwd = out / rel
            rev = subprocess.run(["git", "apply", "-R", "-p1", pf], cwd=cwd, capture_output=True, text=True)
            if rev.returncode != 0:
                raise RuntimeError(f"patch does not revert cleanly: {rev.stderr[:300]}")
            fwd = subprocess.run(["git", "apply", "--check", "-p1", pf], cwd=cwd, capture_output=True, text=True)
            if fwd.returncode != 0:
                raise RuntimeError("forward patch does not apply after the revert")
        finally:
            os.unlink(pf)
        for line in patch.splitlines():
            if line.startswith(("--- a/", "+++ b/")):
                p = line[6:]
                fp = out / rel / p
                record["changed"][p] = hashlib.sha256(fp.read_bytes()).hexdigest() if fp.exists() else None
        record["patch_sha256"] = hashlib.sha256(patch.encode()).hexdigest()
    (out / "overlay.json").write_text(json.dumps(record, indent=1))
    return record


def python_of(venv: str | Path) -> str:
    return str(Path(venv) / "bin" / "python")

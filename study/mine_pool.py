#!/usr/bin/env python3
"""Mine candidate fixes on Qiskit main by structure only, and package each fault's generator input.

    mine_pool.py candidates --qiskit QISKIT_CLONE --out main_since_cutoff.json
    mine_pool.py package    --qiskit QISKIT_CLONE --base BASE_WORKTREE --pool pool.json --out inputs

`candidates` lists first-parent commits on main from 1 July 2026 up to the base commit 6e778a1a2 (10 December 2026) with counts of changed
Python, Rust and test files and whether a release note has a `fixes` section. It prints ids and counts only.
`package` writes, for each pool fault, the source files its fix changed (Python under qiskit/, Rust under
crates/) as they were at the fix's parent commit, plus a manifest. No diff, title, message or test of a fix is
written or printed.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

SINCE, BASE = "2026-07-01", "6e778a1a2d8bbfad28070e65204c8079620ecf54"


def git(repo, *a, inp=None):
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, input=inp)


def candidates(repo: Path, out: Path) -> None:
    rows = []
    log = git(repo, "log", BASE, "--first-parent", f"--since={SINCE}", "--format=%H %cs").stdout
    for line in log.splitlines():
        h, d = line.split()
        paths = [f.split("\t")[-1] for f in git(repo, "show", "--name-status", "--format=", h).stdout.splitlines()]
        notes = [p for p in paths if p.startswith("releasenotes/notes/") and p.endswith(".yaml")]
        is_fix = any(re.search(r"^fixes:", git(repo, "show", f"{h}:{n}").stdout, re.M) for n in notes)
        m = re.search(r"\(#(\d+)\)\s*$", git(repo, "log", "-1", "--format=%s", h).stdout)
        rows.append({"commit": h, "date": d, "pr": m.group(1) if m else None, "fix": is_fix,
                     "py_src": sum(p.startswith("qiskit/") and p.endswith(".py") for p in paths),
                     "rust": sum(p.startswith("crates/") or p.endswith(".rs") for p in paths),
                     "tests": sum(p.startswith("test/") for p in paths)})
    out.write_text(json.dumps(rows, indent=0))
    fix = [r for r in rows if r["fix"]]
    print("commits", len(rows), "fixes", len(fix),
          "python-only with tests", sum(1 for r in fix if r["py_src"] and not r["rust"] and r["tests"]),
          "rust-touching", sum(1 for r in fix if r["rust"]))


def package(repo: Path, base: Path, pool: Path, out: Path) -> None:
    p = json.loads(pool.read_text())
    for r in p["pool"] + p["rust_pool"]:
        names = git(repo, "show", "--name-only", "--format=", r["commit"]).stdout.split()
        src = [n for n in names if (n.startswith("qiskit/") and n.endswith(".py"))
               or (n.startswith("crates/") and n.endswith(".rs"))]
        patch = git(repo, "diff", f"{r['commit']}^", r["commit"], "--", "qiskit/", "crates/").stdout
        if git(base, "apply", "--check", "-R", "-", inp=patch).returncode:
            print(r["pr"], "revert does not apply on base")
            continue
        d = out / r["pr"]
        files = []
        for f in src:
            old = git(repo, "show", f"{r['commit']}^:{f}")
            if old.returncode:          # file created by the fix
                continue
            t = d / f
            t.parent.mkdir(parents=True, exist_ok=True)
            t.write_text(old.stdout)
            files.append(f)
        (d / "MANIFEST.json").write_text(json.dumps({"fault": r["pr"], "base": p["base"]["commit"][:9],
            "files": files, "content": "source files changed by the fix, at the fix's parent commit"}, indent=1))
    print("packaged", len(list(out.iterdir())))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("candidates"); a.add_argument("--qiskit", type=Path, required=True); a.add_argument("--out", type=Path, required=True)
    b = sub.add_parser("package"); b.add_argument("--qiskit", type=Path, required=True); b.add_argument("--base", type=Path, required=True)
    b.add_argument("--pool", type=Path, required=True); b.add_argument("--out", type=Path, required=True)
    x = ap.parse_args()
    if x.cmd == "candidates":
        candidates(x.qiskit, x.out)
    else:
        package(x.qiskit, x.base, x.pool, x.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

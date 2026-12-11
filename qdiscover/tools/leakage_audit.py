#!/usr/bin/env python3
"""Leakage audit for seed sources.

A seed taken from Qiskit's test suite leaks a fault when it contains that fault's own regression test. For every
fault and every candidate seed reference (a tag or commit) this script reports:

- ``fix_in_ref``: the fix commit is an ancestor of the seed reference
- ``fix_tests_in_ref``: how many test functions added by the fix exist, under the same name, in the same file of
  the seed reference. This also catches backports and cherry-picks, which have other commit ids
- ``touched_test_files``: test files changed by the fix (the files the extractor withholds)

With ``--counts-only`` (used for held-out pools before registration) no fault id, file name or test name is
written or printed. Only aggregate counts are.

    python tools/leakage_audit.py --qiskit <qiskit clone> --r4-repo <06_r4_repo> --cart-repo <cart> \
        --refs 1.0.0 2.5.2 --out audit.json
    python tools/leakage_audit.py --qiskit <clone> --faults pool.json --counts-only --refs 2.6.1 --out counts.json
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CHANGED_TEST = re.compile(r"^([+-])\s*(?:async\s+)?def\s+(test\w*)\s*\(")
FILE_HDR = re.compile(r"^\+\+\+ b/(.+)$")


def git(repo: str, *args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=check)


def fix_tests(repo: str, commit: str) -> tuple[list[str], dict[str, list[str]], dict[str, list[str]]]:
    """Test files changed by a fix and, per file, the test functions it adds (new names) and modifies (a
    definition line of an existing name is replaced)."""
    files = [f for f in git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", commit).stdout.split()
             if f.startswith("test/")]
    plus: dict[str, set[str]] = {}
    minus: dict[str, set[str]] = {}
    cur = None
    for line in git(repo, "show", "--format=", commit, "--", "test/").stdout.splitlines():
        m = FILE_HDR.match(line)
        if m:
            cur = m.group(1)
            continue
        if line.startswith(("--- ", "+++ ")):
            continue
        m = CHANGED_TEST.match(line)
        if m and cur:
            (plus if m.group(1) == "+" else minus).setdefault(cur, set()).add(m.group(2))
    added = {p: sorted(v - minus.get(p, set())) for p, v in plus.items() if v - minus.get(p, set())}
    modified = {p: sorted(v & minus.get(p, set())) for p, v in plus.items() if v & minus.get(p, set())}
    return files, added, modified


def defined_tests(repo: str, ref: str, path: str, cache: dict) -> set[str]:
    key = (ref, path)
    if key not in cache:
        txt = git(repo, "show", f"{ref}:{path}").stdout
        cache[key] = set(re.findall(r"^\s*(?:async\s+)?def\s+(test\w*)\s*\(", txt, re.M))
    return cache[key]


def _load_cache(path: str | None) -> dict:
    if path and Path(path).exists():
        raw = json.loads(Path(path).read_text())
        return {"fix": raw.get("fix3", {}), "defs": {tuple(k.split("\0", 1)): set(v) for k, v in raw.get("defs", {}).items()}}
    return {"fix": {}, "defs": {}}


def _save_cache(path: str | None, cache: dict) -> None:
    if path:
        Path(path).write_text(json.dumps({"fix3": cache["fix"],
                                          "defs": {"\0".join(k): sorted(v) for k, v in cache["defs"].items()}}))


def audit(repo: str, faults: list[dict], refs: list[str], cache_path: str | None = None,
          time_limit_s: float | None = None) -> list[dict] | None:
    """Return one row per fault, or None when the time limit stopped the run (rerun to resume from the cache)."""
    import time
    t0 = time.monotonic()
    store = _load_cache(cache_path)
    cache = store["defs"]
    rows = []
    for f in faults:
        if time_limit_s is not None and time.monotonic() - t0 > time_limit_s:
            _save_cache(cache_path, store)
            return None
        if f["commit"] not in store["fix"]:
            store["fix"][f["commit"]] = fix_tests(repo, f["commit"])
            _save_cache(cache_path, store)
        files, added, modified = store["fix"][f["commit"]]
        row = {"id": f["id"], "registration": f.get("registration"), "pool": f.get("pool"),
               "base": f.get("base"), "commit": f["commit"], "touched_test_files": files,
               "added_tests": sum(len(v) for v in added.values()),
               "modified_tests": sum(len(v) for v in modified.values()), "refs": {}}
        for ref in refs:
            anc = git(repo, "merge-base", "--is-ancestor", f["commit"], ref).returncode == 0
            present = sum(1 for p, names in added.items() for n in names if n in defined_tests(repo, ref, p, cache))
            row["refs"][ref] = {"fix_in_ref": anc, "fix_tests_in_ref": present,
                                "touched_files_in_ref": sum(1 for p in files
                                                            if git(repo, "cat-file", "-e", f"{ref}:{p}").returncode == 0)}
        rows.append(row)
    _save_cache(cache_path, store)
    return rows


def summarise(rows: list[dict], refs: list[str]) -> dict:
    s = {"faults": len(rows), "faults_with_test_changes": sum(bool(r["touched_test_files"]) for r in rows),
         "faults_adding_named_tests": sum(r["added_tests"] > 0 for r in rows),
         "faults_modifying_existing_tests": sum(r["modified_tests"] > 0 for r in rows),
         "distinct_touched_test_files": len({p for r in rows for p in r["touched_test_files"]}), "refs": {}}
    for ref in refs:
        s["refs"][ref] = {
            "fix_in_ref": sum(r["refs"][ref]["fix_in_ref"] for r in rows),
            "fix_tests_in_ref": sum(r["refs"][ref]["fix_tests_in_ref"] > 0 for r in rows),
            "touched_files_in_ref": sum(r["refs"][ref]["touched_files_in_ref"] > 0 for r in rows),
            "leaks_either_way": sum(r["refs"][ref]["fix_in_ref"] or r["refs"][ref]["fix_tests_in_ref"] > 0
                                    for r in rows),
        }
    return s


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--qiskit", required=True)
    ap.add_argument("--faults", help="JSON list of {id, commit, ...}; default: the development faults")
    ap.add_argument("--r4-repo")
    ap.add_argument("--cart-repo")
    ap.add_argument("--refs", nargs="+", required=True)
    ap.add_argument("--counts-only", action="store_true")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cache", help="resume file for fetched test data (not an output)")
    ap.add_argument("--time-limit", type=float, help="stop after this many seconds; rerun to resume")
    a = ap.parse_args()
    if a.faults:
        faults = json.loads(Path(a.faults).read_text())
    else:
        from qdiscover.faults import load_development_faults
        faults = [f.to_json() for f in load_development_faults(a.r4_repo, a.cart_repo)]
    rows = audit(a.qiskit, faults, a.refs, a.cache, a.time_limit)
    if rows is None:
        print("time limit reached, rerun to resume")
        return 3
    summary = summarise(rows, a.refs)
    out = {"summary": summary} if a.counts_only else {"summary": summary, "faults": rows}
    Path(a.out).write_text(json.dumps(out, indent=1))
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

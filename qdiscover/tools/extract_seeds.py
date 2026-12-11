#!/usr/bin/env python3
"""Extract a frozen seed set from Qiskit's developer tests at one reference.

The reference must be a clean seed source according to tools/leakage_audit.py. The script refuses to write
seeds when the audit file shows any leak for that reference, unless --allow-leaks is given for a development
experiment (and then the output manifest records it).

    git -C <qiskit> worktree add --no-checkout <tree> <ref>
    git -C <tree> sparse-checkout set test/python && git -C <tree> checkout
    python tools/extract_seeds.py --tree <tree> --ref <ref> --audit audit.json --out seeds_<ref>.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from qdiscover.seeds import extract_tree, write_seeds  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tree", required=True)
    ap.add_argument("--ref", required=True)
    ap.add_argument("--audit", required=True, help="output of tools/leakage_audit.py that includes --ref")
    ap.add_argument("--out", required=True)
    ap.add_argument("--all-dirs", action="store_true", help="do not limit to compilation-related folders")
    ap.add_argument("--allow-leaks", action="store_true")
    ap.add_argument("--soft-asserts", action="store_true", help="keep developer assertions as soft assertions")
    ap.add_argument("--inline-fixtures", action="store_true", help="inline setUp, class attributes and helpers")
    ap.add_argument("--expand-params", action="store_true", help="one seed per ddt data value (at most 4 per test)")
    a = ap.parse_args()
    audit = json.loads(Path(a.audit).read_text())
    ref = audit["summary"]["refs"].get(a.ref)
    if ref is None:
        print(f"the audit does not cover {a.ref}")
        return 2
    if ref["leaks_either_way"] and not a.allow_leaks:
        print(f"{a.ref} leaks {ref['leaks_either_way']} audited faults; refusing")
        return 2
    from qdiscover.seeds import COMPILATION_TEST_DIRS
    seeds, drops = extract_tree(a.tree, include_dirs=None if a.all_dirs else COMPILATION_TEST_DIRS,
                                soft_asserts=a.soft_asserts, inline_fixtures=a.inline_fixtures,
                                expand_params=a.expand_params)
    m = write_seeds(seeds, drops, a.out, source_ref=a.ref)
    m["audit_leaks"] = ref["leaks_either_way"]
    m["soft_asserts"] = a.soft_asserts
    m["inline_fixtures"] = a.inline_fixtures
    m["expand_params"] = a.expand_params
    m["python"] = sys.version.split()[0]
    m["audit_sha256"] = __import__("hashlib").sha256(Path(a.audit).read_bytes()).hexdigest()
    Path(a.out).with_suffix(".manifest.json").write_text(json.dumps(m, indent=1))
    print(json.dumps(m, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

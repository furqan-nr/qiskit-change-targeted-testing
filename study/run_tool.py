#!/usr/bin/env python3
"""Run a frozen qdiscover tool with prebuilt fault installations for faults that change Rust code.

    run_tool.py --prebuilt prebuilt.json <tool.py> [tool arguments]

prebuilt.json maps a fix commit to a virtual environment in which Qiskit was built from source with that fix
reverted. For those commits the frozen tools receive a copy of the prebuilt installation instead of a Python
patch overlay. Every other fault, and the null control, is handled by the unchanged tools. The frozen tool files
are not modified.
"""
from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path

QD = Path(__file__).resolve().parent.parent / "qdiscover"
sys.path.insert(0, str(QD))

import qdiscover.overlay as ov  # noqa: E402

TAG = "PREBUILT:"


def main() -> None:
    args = sys.argv[1:]
    if args[:1] != ["--prebuilt"]:
        raise SystemExit(__doc__)
    prebuilt = json.loads(Path(args[1]).read_text())
    tool, rest = args[2], args[3:]
    orig_fix, orig_make = ov.fix_patch, ov.make_overlay

    def fix_patch(repo, commit):
        return TAG + commit if commit in prebuilt else orig_fix(repo, commit)

    def make_overlay(base_venv, out, *, patch=None):
        if patch and patch.startswith(TAG):
            commit = patch[len(TAG):]
            rec = orig_make(prebuilt[commit], out, patch=None)
            rec.update({"prebuilt": prebuilt[commit], "commit": commit, "reverted": True})
            (Path(out) / "overlay.json").write_text(json.dumps(rec, indent=1))
            return rec
        return orig_make(base_venv, out, patch=patch)

    ov.fix_patch, ov.make_overlay = fix_patch, make_overlay
    sys.argv = [tool, *rest]
    sys.path.insert(0, str(Path(tool).resolve().parent))
    runpy.run_path(tool, run_name="__main__")


if __name__ == "__main__":
    main()

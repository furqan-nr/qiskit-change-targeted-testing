#!/usr/bin/env python3
"""Prepare the 44 held-out faults for the R5 session driver and the fix-test check.

    prep.py --qiskit <clone> --wheels <folder with null/ and one folder per Rust fault> --site <clean site> --out <builds>

Writes <out>/faults/<id>/overlay with only the files that differ from the clean installation, an empty <out>/benign,
and <out>/prep_record.json. Python faults: the fix's changes under qiskit/ are reverted on a copy of the clean
package (same rule as the registered study). Rust faults: the package files of the prebuilt wheel.
"""
import argparse, filecmp, hashlib, json, shutil, subprocess, sys, tempfile, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ap = argparse.ArgumentParser()
for k in ("--qiskit", "--wheels", "--site", "--out"):
    ap.add_argument(k, required=True, type=Path)
ap.add_argument("--only", nargs="*", default=[])
a = ap.parse_args()
clean, rec = a.site / "qiskit", {}
(a.out / "benign").mkdir(parents=True, exist_ok=True)


def collect(tree, dest):
    """Files of tree/qiskit that differ from clean go to dest. Files missing in the fault build are an error."""
    changed = {}
    skip = lambda p: "__pycache__" in p.parts
    for p in sorted((tree / "qiskit").rglob("*")):
        if p.is_file() and not skip(p):
            r = p.relative_to(tree)
            c = a.site / r
            if not c.exists() or not filecmp.cmp(p, c, shallow=False):
                (dest / r).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dest / r)
                changed[str(r)] = hashlib.sha256(p.read_bytes()).hexdigest()
    gone = [str(p.relative_to(a.site)) for p in clean.rglob("*")
            if p.is_file() and not skip(p) and not (tree / p.relative_to(a.site)).exists()]
    return changed, gone


for f in json.loads((HERE / "faults44.json").read_text()):
    if a.only and f["id"] not in a.only:
        continue
    dest = a.out / "faults" / f["id"] / "overlay"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        if f["stratum"] == "rust":
            whl = next((a.wheels / f["id"]).glob("*.whl"))
            zipfile.ZipFile(whl).extractall(t)
        else:
            shutil.copytree(clean, t / "qiskit", ignore=shutil.ignore_patterns("__pycache__"))
            d = subprocess.run(["git", "-C", str(a.qiskit), "diff", f"{f['commit']}^", f["commit"], "--", "qiskit/"],
                               capture_output=True, text=True, check=True).stdout
            subprocess.run(["git", "init", "-q"], cwd=t, check=True)
            for extra in (["-R"], ["--check"]):          # revert, then the forward patch must apply
                subprocess.run(["git", "apply", *extra, "-p1", "-"], cwd=t, input=d, text=True, check=True)
        ch, gone = collect(t, dest)
    rec[f["id"]] = dict(commit=f["commit"], stratum=f["stratum"], changed=ch, missing=gone)
    print(f["id"], f["stratum"], len(ch), "changed", len(gone), "missing", flush=True)
    if not ch or gone:
        sys.exit(f"{f['id']}: unusable overlay")
(a.out / "prep_record.json").write_text(json.dumps(rec, indent=1))

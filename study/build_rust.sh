#!/bin/bash
# Build one Rust-stratum fault installation from source.
# Usage: build_rust.sh QISKIT_CLONE BASE_WORKTREE CLEAN_VENV OUT_DIR <fault-id|null> <fix-commit|->
# BASE_WORKTREE is a git worktree of Qiskit at the base commit, CLEAN_VENV a venv with maturin and the clean build.
set -e
REPO=$1; Q=$2; CLEAN=$3; OUT=$4; ID=$5; C=$6
W=$OUT/wheels/$ID; V=$OUT/venvs/$ID
cd "$Q"
git checkout -q -- qiskit crates
git clean -fdq qiskit crates
if [ "$C" != "-" ]; then git -C "$REPO" diff "$C^" "$C" -- qiskit/ crates/ | git apply -R; fi
rm -rf "$W"; mkdir -p "$W"
"$CLEAN/bin/maturin" build --release -i "$CLEAN/bin/python" --out "$W" > "$W/build.log" 2>&1
rm -rf "$V"; mkdir -p "$(dirname "$V")"; cp -a "$CLEAN" "$V"
sed -i "s#$CLEAN#$V#g" "$V/bin/activate" "$V"/bin/pip* "$V/pyvenv.cfg" 2>/dev/null || true
"$V/bin/python" -m pip install -q --no-deps --force-reinstall "$W"/*.whl
git checkout -q -- qiskit crates; git clean -fdq qiskit crates
sha256sum "$W"/*.whl

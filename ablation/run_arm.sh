#!/bin/bash
# One arm of the ablation on one machine, with the registered pipeline. Usage: run_arm.sh <M|P|N> <package folder>
# The folder of this script holds programs_<arm>.jsonl and PROGRAMS_ABLATION.sha256.
# The package is the one used for the registered baselines (repo v1.0, 19 wheels, rust.tsv, faults_all.txt).
set -u
ARM=$1; PKG=$2
HERE=$(cd "$(dirname "$0")" && pwd)
T=${WORKROOT:-/tmp/q1abl}; W=${OUTDIR:-/kaggle/working}
mkdir -p $T/venvs $T/work $T/out $W; cd $T
log(){ echo "[$(date -u +%H:%M:%S)] $*" | tee -a $T/out/job.log; }
save(){ tar czf $W/results_ablation_$ARM.tar.gz -C $T out; }
die(){ log "STOP: $*"; save; exit 1; }
log "arm $ARM, $(nproc) cores"
(cd $HERE && grep " programs_$ARM.jsonl$" PROGRAMS_ABLATION.sha256 | sha256sum -c -) 2>&1 | tee -a $T/out/job.log
[ ${PIPESTATUS[0]} -eq 0 ] || die "the programs do not match their published hash"
command -v uv >/dev/null || pip install -q uv
PYV=3.13.18          # the version of the registered baselines
uv python find $PYV >> $T/out/setup.log 2>&1 || uv python install $PYV >> $T/out/setup.log 2>&1 \
  || { pip install -q -U uv; uv python install $PYV >> $T/out/setup.log 2>&1; } || die "Python $PYV is not available"
[ -d repo ] || cp -r $PKG/repo $T/repo
[ -d qiskit ] || git clone -q https://github.com/Qiskit/qiskit.git $T/qiskit || die "Qiskit repository"
mk(){ uv venv -q --seed -p $PYV $T/venvs/$1 && uv pip install -q --python $T/venvs/$1/bin/python -r $PKG/requirements_clean.txt && uv pip install -q --no-deps --python $T/venvs/$1/bin/python $PKG/wheels/$1/*.whl; }
for w in $PKG/wheels/*; do [ -d $w ] || continue; mk $(basename $w) >> $T/out/setup.log 2>&1 || die "installation of $(basename $w)"; done
python3 - <<PY || die "rust.tsv"
import json
m={}
for l in open("$PKG/rust.tsv"):
    i,c,h=l.rstrip("\n").split("\t"); m[c]="$T/venvs/"+i
json.dump(m,open("$T/prebuilt.json","w"),indent=1)
PY
V=$T/venvs/null; P=$V/bin/python
$P -c "import qiskit,sys;print(qiskit.__version__,sys.version)" | tee -a $T/out/job.log
$P -c "import sympy" 2>/dev/null && die "sympy is installed, the registered run had none"
uv pip freeze --python $P > $T/out/freeze.txt 2>/dev/null
OK=$(cd $T/repo && sha256sum -c FROZEN.sha256 2>/dev/null | grep -c ': OK$'); log "frozen files ok: $OK of $(grep -c . $T/repo/FROZEN.sha256)"
[ $OK -eq $(grep -c . $T/repo/FROZEN.sha256) ] || die "a frozen file differs"
sha256sum $HERE/programs_$ARM.jsonl $PKG/programs.jsonl $PKG/faults_all.txt $PKG/wheels/*/*.whl > $T/out/inputs.sha256
log "setup done"
cd $T/repo/qdiscover
RT="$P $T/repo/study/run_tool.py --prebuilt $T/prebuilt.json"
FAULTS=$(cat $PKG/faults_all.txt); NF=$(echo $FAULTS | wc -w); D=$T/out/$ARM
step(){ # name, command...
  local n=$1; shift; log "$n start"; "$@" > $T/out/$ARM.$n.log 2>&1; local rc=$?; log "$n exit $rc"; save; [ $rc -eq 0 ] || die "$n (see $ARM.$n.log)"; }
log "registered programs on this machine (cost reference)"
$RT tools/pilot.py corpus --python $P --programs $PKG/programs.jsonl --mutants 0 --timeout 120 --out $T/out/method_ref > $T/out/method_ref.log 2>&1; log "reference exit $?"
step corpus $RT tools/pilot.py corpus --python $P --programs $HERE/programs_$ARM.jsonl --mutants 0 --timeout 120 --out $D
step faults $RT tools/pilot.py faults --base-venv $V --qiskit $T/qiskit --faults $FAULTS --work $T/work --timeout 120 --jobs 2 --out $D
step confirm $RT tools/confirm.py --base-venv $V --qiskit $T/qiskit --out $D --work $T/work
step validate $RT tools/validate.py --base-venv $V --qiskit $T/qiskit --out $D --work $T/work
N=$(ls $D/faults/*.json | grep -vc 'confirmed\|validated'); E=$(grep -l '"error":' $(ls $D/faults/*.json | grep -v 'confirmed\|validated') | wc -l)
log "fault results: $N of $((NF+1)), with errors: $E"
if [ $N -eq $((NF+1)) ] && [ $E -eq 0 ]; then log "ALL DONE arm $ARM"; else log "INCOMPLETE arm $ARM"; fi
save

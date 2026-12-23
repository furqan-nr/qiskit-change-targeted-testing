#!/bin/bash
# One Kaggle session. Usage: run_part.sh <1|2|3> <package folder with wheels/> [fixtests|suite|both]
set -u
PART=$1; PKG=$2; WHAT=${3:-both}
HERE=$(cd "$(dirname "$0")" && pwd)
T=${WORKROOT:-/kaggle/temp/p5s5}; OUT=${OUTDIR:-/kaggle/working/part$PART}
R5COMMIT=c2281229f54ad14ee9a2b4b6aeae0b995087125d; CARTCOMMIT=198c867; BASE=6e778a1a2d8bbfad28070e65204c8079620ecf54
mkdir -p $T $OUT; cd $T
log(){ echo "[$(date -u +%H:%M:%S)] $*" | tee -a $OUT/job.log; }
die(){ log "STOP: $*"; exit 1; }
log "part $PART, $(nproc) cores"
command -v uv >/dev/null || pip install -q uv
[ -d r5repo ] || git clone -q https://github.com/furqan-nr/06_r4_repo r5repo; git -C r5repo checkout -q $R5COMMIT || die "R5 repository"
[ -d cartrepo ] || git clone -q https://github.com/furqan-nr/cart cartrepo; git -C cartrepo checkout -q $CARTCOMMIT || die "cart repository"
[ -d qiskit ] || git clone -q https://github.com/Qiskit/qiskit qiskit; git -C qiskit checkout -q $BASE || die "Qiskit repository"
(cd r5repo && python3 tools/freeze_r5.py --check) >> $OUT/job.log 2>&1; log "frozen R5 file check: exit $?"
if [ ! -f site.ok ]; then
  uv venv -q --seed -p 3.13 v || die venv
  uv pip install -q --python v/bin/python pytest ddt hypothesis || die "test tools"
  uv pip install -q --python v/bin/python --target site -r $HERE/requirements.txt || die dependencies
  uv pip install -q --no-deps --python v/bin/python --target site $PKG/wheels/null/*.whl || die "clean wheel"
  touch site.ok
fi
P=$T/v/bin/python
PYTHONPATH=$T/site $P -c "import qiskit,sys;print(qiskit.__version__,qiskit.__file__,sys.version)" | tee -a $OUT/job.log
uv pip freeze --python $P --target site > $OUT/freeze.txt 2>/dev/null
IDS=$($P - <<PY
import json
f=json.load(open("$HERE/faults44.json")); print(" ".join(d["id"] for i,d in enumerate(f) if i%3==$PART-1 and (not "${ONLY:-}" or d["id"] in "${ONLY:-}".split())))
PY
)
log "faults: $IDS"
$P $HERE/prep.py --qiskit $T/qiskit --wheels $PKG/wheels --site $T/site --out $T/builds --only $IDS >> $OUT/job.log 2>&1 || die "prep (see job.log)"
cp builds/prep_record.json $OUT/
if [ $WHAT != suite ]; then
  export PYTEST_ADDOPTS="-p unittest.mock"   # some Qiskit test files use unittest.mock without importing it
  log "fix tests start"
  $P r5repo/tools/analysis/validate_fix_tests.py --qiskit-src $T/qiskit --faults $HERE/faults44.json --site $T/site \
     --overlays $T/builds/faults --tests $T/qiskit/test --base main --out $OUT/fixtests --only $IDS 2>&1 | tee -a $OUT/job.log
  log "fix tests done"; tar czf $OUT.tar.gz -C $(dirname $OUT) $(basename $OUT)
fi
if [ $WHAT != fixtests ]; then
  log "suite start"
  CP=$T/r5repo:$T/cartrepo/cart/src:$T/cartrepo/obsaware/src
  (cd r5repo && PYTHONPATH=$T/site:$CP R5_CODE_PATH=$CP REVEAL_DATA=$T/r5repo/data PYTHONUNBUFFERED=1 \
    $P -m r5.session5 --base main --site $T/site --builds $T/builds --out $OUT/session --tmp $T/tmp) >> $OUT/session.log 2>&1
  log "suite exit $?"; tail -3 $OUT/session.log | tee -a $OUT/job.log
fi
tar czf $OUT.tar.gz -C $(dirname $OUT) $(basename $OUT)
if [ $WHAT = fixtests ]; then log "FIX TESTS DONE: $(ls $OUT/fixtests/*.json | wc -l) faults"
elif [ -f $OUT/session/DONE ]; then log "ALL DONE"; else log "session not finished (run the cell again)"; fi

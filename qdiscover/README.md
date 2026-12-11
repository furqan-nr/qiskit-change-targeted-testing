# qdiscover: discovering Qiskit compiler regressions that developer tests miss

Status: **development, before registration R6.** Nothing here is registered and no held-out fault has been
built, run or inspected.

## Purpose

Registrations R3, R4 and R5 ([furqan-nr/cart](https://github.com/furqan-nr/cart),
[furqan-nr/06_r4_repo](https://github.com/furqan-nr/06_r4_repo)) evaluated suites that cover code and input
features. The best of them, S5, detected 7 of 52 held-out real faults. The faults' own regression tests show
that most of the missed faults are reachable by short, targeted API usages of the kind found in Qiskit's
developer tests. This repository builds a method that starts from those usages:

1. **seeds** extracted from Qiskit's developer tests at a release that predates every evaluated fix
2. **generation** by mutation and splicing of seeds, with validity checked on clean Qiskit
3. **execution** in a fresh process per program, with instrumented compiler entry points
4. an **oracle portfolio** with three-valued verdicts (pass, fail, unassessable)
5. **triage**: minimisation, deduplication, stage classification and export as pytest tests

## Layout

| Path | What |
|---|---|
| `qdiscover/verdict.py` | three-valued verdicts. Unassessable is never counted as pass |
| `qdiscover/fingerprint.py` | structured fingerprint: header, operations with classical arguments and conditions, definitions of non-standard operations, layout, property-set keys. A part that cannot be encoded is recorded as failed, never as a label |
| `qdiscover/oracles.py` | crash, hang, semantic equivalence (layout, permutation, ancilla and measurement aware), target conformance, fingerprint exposure |
| `qdiscover/metamorphic.py` | inverse-pair insertion, bind order, pass-manager reuse, register renaming |
| `qdiscover/execute.py`, `qdiscover/_child.py` | fresh-process and batch execution with a hang watchdog, end-to-end CPU cost, thread settings set before import, instrumentation of `transpile`, pass-manager runs and pass calls, in-run semantic and reuse checks, soft assertions, stage of each failure |
| `qdiscover/seeds.py` | seed extraction from developer tests, with developer assertions kept as soft assertions |
| `qdiscover/generate.py` | nine mutation operators on seed programs, and input transplant between seeds |
| `qdiscover/compare.py` | clean stability screen, alarms (crash, hang, semantic, reuse, assertion) and exposure |
| `qdiscover/overlay.py` | Python-only fault installations (and null installations) for development work |
| `qdiscover/triage.py` | delta-debugging minimiser, alarm signatures, export as pytest tests |
| `qdiscover/faults.py` | the 138 development faults of R3, R4 and R5, read from the archived repositories |
| `tools/leakage_audit.py` | for each fault and candidate seed reference: fix ancestry and presence of the fix's added tests |
| `tools/extract_seeds.py` | writes a frozen seed set with a manifest, and refuses a reference the audit shows to leak |
| `tools/feasibility_counts.py` | fault-blind counts of candidate fixes for a fresh pool |
| `tools/pilot.py` | development pilot: build and screen a corpus on clean Qiskit, run it on fault overlays |
| `tools/random_arm.py` | comparator: random programs through the same entry points and oracles |
| `tools/confirm.py` | reruns alarms in fresh processes (twice clean, once on the fault) and summarises detections |
| `tools/cut_corpus.py` | cuts an arm in frozen order to an equal clean cost |
| `tools/compare_arms.py` | per-fault comparison of arms and a one-sided exact sign test on discordant faults |
| `tools/distil.py` | minimises confirmed findings and exports them as regression tests, checked on clean and fault |
| `tools/oracle_power.py` | diagnostic: do the oracles see a fault when a program reaches the developer's trigger |
| `docs/DESIGN_LOG.md` | design decisions and development observations |
| `docs/dev/` | development evidence (development faults only) |
| `tests/` | unit tests, including the review's minimal demonstrations of the old fingerprint's blind spots |

## Reuse of earlier code

Code from `furqan-nr/06_r4_repo` (fault builds, mining rules, controls) is imported from that repository, not
copied. `tests/legacy.py` reproduces the old fingerprint only so that the tests can show each blind spot.

## Running the tests

```
python -m venv .venv
.venv/bin/pip install "qiskit==2.5.2" pytest numpy
.venv/bin/python -m pytest -q
```

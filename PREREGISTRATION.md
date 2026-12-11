# Pre-registration: change-targeted law generation for the Qiskit transpiler

Authors: Furqan Nasir, Muhammad Arif Shah, Iftikhar Alam. Version 1, 11 December 2026. Hashes of every frozen file are in `FROZEN.sha256` at the repository root.

## 1. Background and status at posting

Development work on Qiskit 2.6.1 (not registered) found that seeded generation, fix-module test amplification and a generic law library detected none of 14 untouched faults. Law programs written from the source files a fix changed detected 3 of 5 recent faults, both when written by an author and when written by fresh, audited generator sessions (dry run on development faults only). Nothing in this registration has been run on any pool fault, except building each fault installation and checking that it imports. No title, diff, test or issue of any pool fault was read by the authors.

## 2. Hypotheses

- **H1.** Law programs generated from the pre-fix versions of the source files a fix changed detect more pool faults than each baseline arm at equal clean cost.
- **H2.** Some detections require a matched oracle (crash, hang, semantic, conformance, reuse, parameter contract) beyond soft assertions.

## 3. Fault pool

- **Source:** first-parent commits on Qiskit `main` merged from 1 July 2026 to 10 December 2026.
- **Inclusion:** adds a release note with a `fixes` section, touches `test/`, and the reverse of its changes under `qiskit/` and `crates/` applies cleanly on the base.
- **Exclusions decided before any run:** 16920, 16988, 17117, 17269, 17297 (used in development). 17274 (title seen by an author). 16729 (discussed in an author's thesis). 17152 (revert does not apply). 17683 (its built installation is byte-identical to clean, because the fix is in the C API). Fixes touching Rust whose revert does not apply on the base are out of scope (37 of 57).
- **Python stratum, 26 faults:** 10151, 16183, 16234, 16431, 16459, 16492, 16530, 16538, 16639, 16718, 16827, 16892, 16997, 17098, 17099, 17123, 17161, 17318, 17349, 17359, 17430, 17434, 17472, 17498, 17500, 17651.
- **Rust stratum, 18 faults:** 15542, 16656, 16781, 16834, 16883, 16884, 16896, 16944, 16950, 17046, 17165, 17432, 17435, 17524, 17592, 17613, 17645, 17662.
- Mining and packaging: `study/mine_pool.py`. Candidate list: `study/main_since_cutoff.json`. Pool, commits and wheel hashes: `study/pool.json`.

## 4. Installations

- **Clean:** Qiskit `main` at `6e778a1a2d8bbfad28070e65204c8079620ecf54`, built from source with maturin in release mode (wheel hash in `study/pool.json`).
- **Python stratum:** clean with the fix's Python changes reverted by the frozen overlay tooling.
- **Rust stratum:** built from source with the fix's `qiskit/` and `crates/` changes reverted (`study/build_rust.sh`), installed through `study/run_tool.py`, which leaves the shared tools unchanged.
- **Null control:** clean through the same overlay path.

## 5. Arms

| Arm | Input | Programs |
|---|---|---|
| **Method** | Pre-fix versions of the source files the fix changed (`study/inputs/`) | One fresh session of the large language model Claude Opus 5.5 (Anthropic) per fault, instruction `study/SESSION_INSTRUCTION.md`, task `study/PROMPT.md` (built by `study/prompts.py` into `study/prompts/`). Run once. |
| Generic laws | None | `qdiscover/tools/laws.py` output, 159 programs (`study/generic_laws.jsonl`) |
| Seeded generation | Developer tests of Qiskit 2.0.0 | `qdiscover/tools/extract_seeds.py` with soft assertions, inlined fixtures and expanded parameters, then the frozen v0.4 operators |
| Fix-module amplification | The fix's changed test files at its parent commit | `qdiscover/tools/reach_power.py` |
| Random | None | `qdiscover/tools/random_arm.py --seed 2026` |

**Generator sessions.** Each session may read only its prompt file. `study/audit_sessions.py` records every tool call and the share of the prompt read, and stores the final answer verbatim. A session that calls any other tool or reads any other file is discarded and counts as zero programs for that fault. It is not re-run. A response that cannot be parsed counts as zero programs.

## 6. Procedure

Frozen development pipeline: clean corpus (two runs, unstable programs dropped), every program against every pool fault and the null control, fresh-process confirmation, then validation: no alarm on the null installation, 20 identical clean runs, alarm in 3 of 3 fault runs. Timeout 120 s per program.

## 7. Outcomes

- **Primary:** number of pool faults validated by the method's own programs for that fault.
- **Secondary:** validated faults by any program of each arm. Clean CPU per validated fault. Method detections that need a matched oracle (H2). Cross detections by programs written for another fault. Results by stratum.

## 8. Equal cost

Seeded and random arms are cut to the method arm's total clean CPU with `qdiscover/tools/cut_corpus.py`. The amplification arm is cut per fault to the method's clean CPU for that fault. The generic law arm is reported at full size and also cut to equal cost.

## 9. Analysis

- Proportions with 95% Wilson intervals.
- H1: exact one-sided sign test on discordant faults, method against each baseline (primary outcome for the method, any-program detection for baselines), Holm correction over four comparisons, alpha 0.05.
- H2: count and list, descriptive.
- Any other analysis is labelled post hoc.

## 10. Deviations

- Generator model or version different from the one named: recorded, run continues.
- Installation fails to import at run time: fault excluded and reported.
- No program, prompt, input or tool changes after posting. Defects found on the clean installation are reported separately (RQ5) and do not count as detections.

## 11. Development history disclosed

The generator was first planned as an API call at temperature 0. It was changed to audited fresh sessions on 11 December because no API key was available. The dry run used this final setup on the five development faults.

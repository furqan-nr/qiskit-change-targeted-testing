# Correction to the pre-registration of 11 December 2026

Version 1.0 stays unchanged. This note corrects statements in Section 1. It is dated 23 December 2026, after the results were known.

## What the registration said
"Nothing in this registration has been run on any pool fault, except building each fault installation and checking that it imports. No title, diff, test or issue of any pool fault was read by the authors."

## What the records show
1. **Titles.** The commit subjects of 16 of the 44 faults were read while selecting faults for an earlier study: 10151, 16459, 16492, 16530, 16538, 16639, 16656, 16834, 16883, 16884, 16896, 16950, 17046, 17161, 17165, 17318.
2. **Earlier studies.** Thirteen of the 44 were evaluated in two earlier studies by the same authors: 16656 and 16884 in the first, and 10151, 16459, 16492, 16530, 16538, 16834, 16883, 16896, 16950, 17046 and 17165 in the second. The fix tests of nine of these were read and classified. The patches of 16656 and 16884 were used to build and diagnose them.
3. **Development runs of this study.** Five of the 44 (10151, 16459, 16492, 16530, 16538) were among the 25 development faults on Qiskit 2.6.1. Random generation, seeded generation, test amplification, generic laws and the pilot programs had been run on them. None was validated.

## Why it happened
The pool was mined from Qiskit main as a separate project and was not compared with the fault lists of the earlier studies. The overlap was found on 19 December 2026.

## What it affects
- The generator sessions saw only the source files before the fix. The audit of all 44 sessions is unchanged.
- The authors had prior contact with these faults, so the pool was not fully unseen by the designers.

## Results without these faults (computed after the results were known)

| Faults kept | Method | Each baseline | One-sided p | Holm p |
|---|---|---|---|---|
| All 44 | 11 | 0 | 0.0005 | 0.002 |
| Without the 13 used earlier | 8 of 31 | 0 | 0.004 | 0.016 |
| Without the 16 whose titles were read | 7 of 28 | 0 | 0.008 | 0.031 |

## Date of the fixes
The registration selected fixes merged from 1 July 2026. Seven pull requests were open before that date: 10151, 15542, 16183, 16234, 16431, 16459 and 16492. Their content could have been public before the June 2026 training cutoff of the generator model.

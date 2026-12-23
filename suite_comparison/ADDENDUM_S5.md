# Addendum: the R5 suite on the 44 held-out faults

Status: approved by the authors and fixed on 23 December 2026, before the suite part was run. The study is planned after the results of the registered study were known, so every result is reported as post hoc with a fixed protocol.

## Question
How many of the 44 faults does the R5 suite detect, compared with the 11 detected by the file-targeted law programs?

## Fixed choices
- **Suites:** S0, S5 and the random suite S1 of registration R5, from `furqan-nr/06_r4_repo` at `c228122`, unchanged. The checks come from `furqan-nr/cart` at `198c867`.
- **Faults and base:** the 44 faults of `faults44.json` on Qiskit main at `6e778a1a2`. Rust faults use the wheels of the 13 December rebuild. Python faults are clean Qiskit with the fix reverted.
- **Detection rule:** the frozen R5 rule (three clean runs, a 20-run clean screen of every differing item, the null control, and an alarm by crash, hang, output or quality check). S1 is cut at S5's clean cost, as in R5.
- **Primary comparison:** faults detected by S5 against faults validated by the method's own programs, two-sided exact sign test on discordant faults, alpha 0.05.
- **Also reported:** S1 and S0 against the method, faults found by both, the 31 faults not used in earlier studies, Python and Rust separately, and the clean cost of each suite.
- **Changes after publication:** none. Deviations are listed with their reason.

## Limits stated in advance
- The two arms use different detection rules. The method was validated with 3 of 3 fault runs. The R5 rule uses one fault run and a clean screen.
- The suite does not know the changed file. The law programs do. The comparison shows the value of the whole approach, not of the laws alone.
- The suite has a larger clean cost than the method, which favours the suite.

## Contact before publication
- Eleven of the 44 faults were run in registration R4 on Qiskit 2.6.1, where the R4 suite detected one of them (16834).
- A rehearsal of the pipeline ran faults 16234 and 16431 and the null control on 1,518 items. Only the number of differing items was displayed (2, 2 and 3). A second rehearsal of the notebook repeated 16234 with the same items, and no result was displayed. No design choice followed from it.

## Fix-test check
Each fix's own tests run on the clean and the fault build with the script used for R5. A fault is active when a test passes on clean and fails on the fault. All 26 Python faults were checked on 23 December 2026 and are active. The 18 Rust faults are pending.

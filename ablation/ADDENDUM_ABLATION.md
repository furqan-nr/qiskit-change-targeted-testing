# Addendum: which part of the method does the work?

Status: approved by the authors and fixed on 23 December 2026, before the first generation session. The study is planned after the registered results were known, so it is reported as post hoc with a fixed protocol.

## Arms

| Arm | Source file given | Laws asked for | Sessions | Prompt |
|---|---|---|---|---|
| M | Yes | Yes | 44 | The registered prompts, unchanged |
| P | Yes | No | 44 | `PROMPT_P.md`, with the same source files |
| N | No | Yes | 44 | `PROMPT_N.md` |

- P differs from M in the task text only. The examples of laws and the list of edge cases are removed, because both tell the generator what to test. P still asks for edge cases in general terms.
- N differs from M in that no file is given or named. The 44 sessions of N share one prompt.

## Sessions
- **Model:** Claude Opus 5.5, as in the registered study, in all three arms. The model reported by each session record is stored. If any session reports another model, generation stops.
- One fresh session per fault and arm. A session may read only its prompt file. Instruction: `study/SESSION_INSTRUCTION.md`, and for N `SESSION_INSTRUCTION_N.md`, which does not mention source files.
- The order of the 132 sessions is random and fixed in `SESSION_ORDER.json`.
- Every session is audited with `study/audit_sessions.py`. A session that breaks the rules counts as zero programs and is not repeated.
- A session that ends without a final answer for a technical reason (for example a usage limit) is repeated once and recorded.
- No program is run until all 132 sessions are finished and the programs are hashed.

## Execution
The registered pipeline without change: clean corpus, 44 faults and the null control, confirmation in fresh processes, and validation. Same base, same wheels, same 120 s timeout. `sympy` stays absent, as in the registered run.

## Outcomes and analysis
- **M and P:** faults validated by the arm's own programs for that fault.
- **N:** faults validated by any of its programs, because no program of N has a target. This favours N.
- **Comparisons:** M against P, and M against N. Two-sided exact sign tests on discordant faults, Holm correction over the two, alpha 0.05.
- **Repeat:** agreement per fault between M and the registered run, descriptive.
- **Also reported:** any-program detection for all arms, valid programs, clean CPU cost, and the share of programs that fail on clean Qiskit.
- A difference that is not significant is reported as inconclusive, not as equality.

## Limits stated in advance
- The 44 faults and their results are known to the authors. The prompts of P and N were written with that knowledge.
- With 44 faults and about 11 detections, only a large difference can be shown.
- Seven of the 44 pull requests were open before the model's training cutoff. This applies equally to the three arms.

# Deviations from the ablation protocol

## 1. Session runner (23 December 2026, after the first session and before any program was run)
- **What happened:** the first session of the fixed order (N/15542) ran in the planned environment and returned a final answer. That environment stored no session record, so the audit and the model check could not be done. Generation stopped.
- **Change:** all 132 sessions run with the command line version of the same model, Claude Opus 5.5 (`claude-opus-5-5`), through `run_sessions.py`. Only the Read tool is available. The complete session records are stored.
- **First session:** its answer is discarded, because it cannot be audited. N/15542 is generated again. This is not the technical repeat of the protocol, since the session had ended with an answer. The answer was not run on any installation and played no part in this decision.
- **File name:** every session sees its prompt as `prompt.md` in an empty folder. The fault number no longer appears in the path.
- **Effect:** the three arms use the same runner, so the comparisons between them are not affected. The runner differs from the one of the registered study, so the comparison of arm M with the registered run also includes this change.
- **Unchanged:** prompts, instructions, session order, model, number of sessions, audit rules, outcomes and analysis.

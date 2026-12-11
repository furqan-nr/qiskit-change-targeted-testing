# Change-targeted law generation for the Qiskit transpiler

Registration and replication repository. Version `v1.0-registration` is the frozen pre-registration, published before any test generation or run on the held-out faults. Later versions add the results and the paper's replication material.

## Contents

| Path | What it is |
|---|---|
| `PREREGISTRATION.md` | Hypotheses, fault pool, installations, arms, procedure, outcomes, analysis |
| `FROZEN.sha256` | SHA-256 of every frozen file. Check with `sha256sum -c FROZEN.sha256` |
| `study/mine_pool.py` | Mines the candidate fixes by structure only and packages each fault's generator input |
| `study/main_since_cutoff.json`, `study/pool.json` | Candidate commits and the held-out pool (44 faults) |
| `study/inputs/` | Generator input per fault: the source files the fix changed, at the fix's parent commit (Qiskit, Apache License 2.0) |
| `study/PROMPT.md`, `study/prompts.py`, `study/prompts/` | Prompt template, builder, and the built prompts |
| `study/SESSION_INSTRUCTION.md`, `study/audit_sessions.py` | Instruction for each generator session and the audit of its transcript |
| `study/build_rust.sh`, `study/run_tool.py` | Builds Rust-stratum fault installations and runs the shared tools with them |
| `study/generic_laws.jsonl` | The generic law baseline |
| `qdiscover/` | Execution, oracles, fault overlays, confirmation and validation |

## Reproducing the pool and the prompts

```bash
git clone https://github.com/Qiskit/qiskit.git
git -C qiskit worktree add ../qiskit-base 6e778a1a2d8bbfad28070e65204c8079620ecf54
python study/mine_pool.py candidates --qiskit qiskit --out /tmp/candidates.json
python study/mine_pool.py package --qiskit qiskit --base qiskit-base --pool study/pool.json --out /tmp/inputs
python study/prompts.py prompts --inputs /tmp/inputs --out /tmp/prompts
diff -r /tmp/inputs study/inputs && diff -r /tmp/prompts study/prompts
```

## Authors

Furqan Nasir, Muhammad Arif Shah, Iftikhar Alam.

#!/usr/bin/env python3
"""Build one generator prompt per fault from its packaged input, and collect generated programs.

    prompts.py prompts --inputs inputs --out prompts
    prompts.py collect --responses responses --out programs.jsonl

The prompt template (PROMPT.md) and this script are frozen by hash before any held-out run. Each response is a
JSON record written by audit_sessions.py with the generator's answer stored verbatim.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent


def build_prompts(inputs: Path, out: Path) -> None:
    template = (HERE / "PROMPT.md").read_text()
    out.mkdir(parents=True, exist_ok=True)
    for d in sorted(p for p in inputs.iterdir() if p.is_dir()):
        man = json.loads((d / "MANIFEST.json").read_text())
        blocks = [f"### {f}\n\n```{'rust' if f.endswith('.rs') else 'python'}\n{(d / f).read_text()}\n```" for f in man["files"]]
        text = template.replace("{FILES}", "\n\n".join(blocks))
        (out / f"{man['fault']}.md").write_text(text)
    print(len(list(out.glob("*.md"))), "prompts")


def collect(responses: Path, out: Path) -> None:
    n = 0
    with out.open("w") as f:
        for r in sorted(responses.glob("*.json")):
            rec = json.loads(r.read_text())
            body = rec["text"]
            m = re.search(r"```(?:jsonl|json)?\s*\n(.*?)```", body, re.S)
            body = m.group(1) if m else body
            for i, line in enumerate(x for x in body.splitlines() if x.strip()):
                try:
                    prog = json.loads(line)
                    code = prog["code"]
                    name = re.sub(r"[^a-z0-9_]+", "_", str(prog.get("name", i)).lower())[:40]
                except Exception:
                    continue
                f.write(json.dumps({"name": f"gen:{rec['fault']}:{i}:{name}", "code": code}) + "\n")
                n += 1
    print(n, "programs")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("prompts"); a.add_argument("--inputs", type=Path, required=True); a.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("collect"); c.add_argument("--responses", type=Path, required=True); c.add_argument("--out", type=Path, required=True)
    x = ap.parse_args()
    if x.cmd == "prompts":
        build_prompts(x.inputs, x.out)
    else:
        collect(x.responses, x.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

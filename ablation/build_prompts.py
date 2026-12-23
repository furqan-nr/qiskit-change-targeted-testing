#!/usr/bin/env python3
"""Build the prompts of the three ablation arms and the session order.

    build_prompts.py --study ../study --out <folder>

Arm M uses the registered prompts unchanged. Arm P replaces only the task text before the source files. Arm N has
one prompt without source files, copied once per session. The session order is random with a fixed seed.
"""
import argparse, hashlib, json, random
from pathlib import Path

HERE = Path(__file__).resolve().parent
ap = argparse.ArgumentParser()
ap.add_argument("--study", type=Path, required=True)
ap.add_argument("--out", type=Path, required=True)
a = ap.parse_args()
head = (a.study / "PROMPT.md").read_text().split("{FILES}")[0]
tail = (a.study / "PROMPT.md").read_text().split("{FILES}")[1]
plain = (HERE / "PROMPT_P.md").read_text().split("{FILES}")[0]
none = (HERE / "PROMPT_N.md").read_text()
order, sums = [], []
for src in sorted((a.study / "prompts").glob("*.md")):
    m = src.read_text()
    assert m.startswith(head) and m.endswith(tail), src
    for arm, text in (("M", m), ("P", plain + m[len(head):]), ("N", none)):
        f = a.out / arm / src.name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        order.append(f"{arm}/{src.stem}")
        sums.append(f"{hashlib.sha256(text.encode()).hexdigest()}  {arm}/{src.name}")
random.Random(2026).shuffle(order)
(a.out / "SESSION_ORDER.json").write_text(json.dumps(order, indent=0))
(a.out / "PROMPTS.sha256").write_text("\n".join(sums) + "\n")
print(len(order), "sessions")

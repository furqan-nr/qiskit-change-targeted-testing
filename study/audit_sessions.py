#!/usr/bin/env python3
"""Audit one generator session transcript and store its final answer as a response record.

    audit_sessions.py --transcript T.jsonl --fault ID --prompt prompts/ID.md --out responses/ID.json \
                      [--answer-tool NAME]

The audit lists every tool call the session made. The response is valid only if every call is a Read of the
assigned prompt file. The final assistant text is stored verbatim with the audit result.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path


def walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--transcript", required=True)
    ap.add_argument("--fault", required=True)
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--answer-tool", help="name of the tool call that carries the final answer, if the session runner uses one")
    a = ap.parse_args()
    calls, last_text, model = [], "", None
    for line in Path(a.transcript).read_text().splitlines():
        try:
            rec = json.loads(line)
        except Exception:
            continue
        msg = rec.get("message") if isinstance(rec, dict) else None
        if isinstance(msg, dict) and msg.get("role") == "assistant":
            model = msg.get("model") or model
            texts = [c.get("text", "") for c in msg.get("content", []) if isinstance(c, dict) and c.get("type") == "text"]
            if any(t.strip() for t in texts):
                last_text = "".join(texts)
            for c in msg.get("content", []):
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    inp = c.get("input") or {}
                    if a.answer_tool and c.get("name") == a.answer_tool:   # the channel that returns the answer
                        last_text = inp.get("message") or inp.get("report") or last_text
                        continue
                    calls.append({"tool": c.get("name"), "path": inp.get("file_path"),
                                  "offset": inp.get("offset"), "limit": inp.get("limit")})
    allowed = str(Path(a.prompt).resolve())
    ok = bool(calls) and all(c["tool"] == "Read" and c["path"] and str(Path(c["path"]).resolve()) == allowed for c in calls)
    text = Path(a.prompt).read_text()
    n_lines = text.count("\n") + 1
    seen = set()
    for c in calls:
        if c["tool"] == "Read":
            off = int(c.get("offset") or 1) or 1
            lim = int(c.get("limit") or 2000)
            seen.update(range(off, off + lim))
    covered = sum(1 for i in range(1, n_lines + 1) if i in seen) / n_lines
    out = {"fault": a.fault, "model": model, "generator": "fresh generator session",
           "time": dt.datetime.now(dt.timezone.utc).isoformat(),
           "prompt_sha256": hashlib.sha256(text.encode()).hexdigest(),
           "audit": {"calls": len(calls), "only_prompt_read": ok, "prompt_lines": n_lines,
                     "share_of_prompt_read": round(covered, 4),
                     "other_calls": [c for c in calls if not (c["tool"] == "Read" and c["path"] and str(Path(c["path"]).resolve()) == allowed)]},
           "text": last_text}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, indent=1))
    print(a.fault, "calls", len(calls), "clean audit" if ok else "AUDIT FAILED", "read", round(covered, 3), "chars", len(last_text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Run the 132 generation sessions in the fixed order, one fresh command line session per entry, and audit each one.

    python run_sessions.py --repo <repository folder> --out <results folder> --check      (one trial, not part of the study)
    python run_sessions.py --repo <repository folder> --out <results folder> [--limit N]

Finished entries are skipped, so the same command continues after an interruption. Each session sees one file,
prompt.md, in an otherwise empty folder. The complete session record is stored, checked with
study/audit_sessions.py, and must name the required model in every message.
"""
import argparse, csv, datetime as dt, hashlib, json, os, shutil, subprocess, sys, tempfile, uuid
from pathlib import Path

MODEL = "claude-opus-5-5"
FIELDS = ["order", "arm", "fault", "attempt", "session_id", "models", "audit", "status", "started_utc", "cli_version"]
TRIAL = ("Write one short standalone Python program that checks that 2 + 2 equals 4.\n\nReturn only a JSON Lines block, "
         "one object, with the keys `name` and `code`. Do not explain.\n")

ap = argparse.ArgumentParser()
ap.add_argument("--repo", type=Path, required=True)
ap.add_argument("--out", type=Path, required=True)
ap.add_argument("--limit", type=int, default=0, help="stop after this many sessions")
ap.add_argument("--check", action="store_true", help="one trial session with a dummy task")
a = ap.parse_args()
repo, out = a.repo.resolve(), a.out.resolve()
env = {**os.environ, "PYTHONUTF8": "1"}
cli = shutil.which("claude") or sys.exit("The command 'claude' was not found. Install Claude Code and log in first.")
version = subprocess.run([cli, "--version"], capture_output=True, text=True, encoding="utf-8").stdout.strip()
out.mkdir(parents=True, exist_ok=True)


def session(prompt_bytes, instruction, transcript):
    """One fresh session. Returns session id, exit code, models named in the record, and whether it ended normally."""
    sid = str(uuid.uuid4())
    work = Path(tempfile.mkdtemp(prefix="gen_")).resolve()
    prompt = work / "prompt.md"
    prompt.write_bytes(prompt_bytes)
    cmd = [cli, "-p", "--model", MODEL, "--tools", "Read", "--allowedTools", "Read", "--permission-mode", "dontAsk",
           "--safe-mode", "--strict-mcp-config", "--session-id", sid, "--output-format", "stream-json", "--verbose"]
    transcript.parent.mkdir(parents=True, exist_ok=True)
    with transcript.open("wb") as f:
        r = subprocess.run(cmd, cwd=work, input=instruction.replace("{PROMPT_PATH}", str(prompt)).encode("utf-8"),
                           stdout=f, stderr=subprocess.PIPE, env=env)
    models, ended = set(), False
    for line in transcript.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("type") == "assistant":
            models.add((rec.get("message") or {}).get("model"))
        if rec.get("type") == "result":
            ended = rec.get("subtype") == "success" and not rec.get("is_error")
    if r.returncode or not ended:
        print("   ", r.stderr.decode("utf-8", "replace").strip()[-400:])
    return sid, prompt, sorted(str(m) for m in models), ended and r.returncode == 0


def audit(transcript, fault, prompt, target):
    subprocess.run([sys.executable, str(repo / "study" / "audit_sessions.py"), "--transcript", str(transcript), "--fault", fault,
                    "--prompt", str(prompt), "--out", str(target)], check=True, env=env, stdout=subprocess.DEVNULL)
    d = json.loads(target.read_text(encoding="utf-8"))
    return d["audit"]["only_prompt_read"], d["audit"]["share_of_prompt_read"], len(d["text"])


instr = {"M": (repo / "study" / "SESSION_INSTRUCTION.md").read_text(encoding="utf-8"),
         "N": (repo / "ablation" / "SESSION_INSTRUCTION_N.md").read_text(encoding="utf-8")}
instr["P"] = instr["M"]

if a.check:
    t = out / "check" / "transcript.jsonl"
    sid, prompt, models, good = session(TRIAL.encode(), instr["N"], t)
    if not good:
        sys.exit("CHECK FAILED: the session did not finish. Is Claude Code logged in?")
    clean, share, n = audit(t, "check", prompt, out / "check" / "response.json")
    print("Claude Code", version, "| models:", models, "| only the prompt read:", clean, "| share read:", share, "| answer length:", n)
    if models == [MODEL] and clean and n:
        print("CHECK PASSED")
        sys.exit(0)
    sys.exit("CHECK FAILED")

prompts = out / "prompts"
if not (prompts / "PROMPTS.sha256").exists():
    subprocess.run([sys.executable, str(repo / "ablation" / "build_prompts.py"), "--study", str(repo / "study"), "--out", str(prompts)],
                   check=True, env=env)
sums = dict(reversed(x.split("  ")) for x in (repo / "ablation" / "PROMPTS.sha256").read_text().splitlines() if x)
order = json.loads((repo / "ablation" / "SESSION_ORDER.json").read_text())
log = out / "sessions.tsv"
rows = list(csv.DictReader(log.open(encoding="utf-8"), delimiter="\t")) if log.exists() else []
ran = 0
for i, key in enumerate(order, 1):
    arm, fault = key.split("/")
    mine = [r for r in rows if r["arm"] == arm and r["fault"] == fault]
    if any(r["status"] == "finished" for r in mine):
        continue
    if len(mine) >= 2:
        sys.exit(f"{key}: two technical failures. Stop and decide with the authors.")
    if a.limit and ran >= a.limit:
        print("Limit reached. Run the same command to continue.")
        break
    body = (prompts / arm / f"{fault}.md").read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(body).hexdigest() != sums[f"{arm}/{fault}.md"]:
        sys.exit(f"{key}: the prompt does not match PROMPTS.sha256")
    n = len(mine) + 1
    start = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    print(f"[{i}/132] {key} attempt {n}", flush=True)
    t = out / "transcripts" / arm / f"{fault}.{n}.jsonl"
    sid, prompt, models, good = session(body, instr[arm], t)
    status, res = "technical failure", ""
    if good:
        target = out / "responses" / arm / f"{fault}.json"
        clean, share, chars = audit(t, fault, prompt, target)
        res, status = f"{'clean' if clean else 'FAILED'} share={share}", "finished"
        if not chars:
            status = "technical failure"
            target.replace(t.with_suffix(".noanswer.json"))
        if models != [MODEL]:
            status = "wrong model"
            if target.exists():
                target.replace(t.with_suffix(".wrongmodel.json"))
    row = dict(zip(FIELDS, [i, arm, fault, n, sid, ",".join(models), res, status, start, version]))
    new = not log.exists()
    with log.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS, delimiter="\t")
        if new:
            w.writeheader()
        w.writerow(row)
    rows.append({k: str(v) for k, v in row.items()})
    ran += 1
    print("   ", status, res, models, flush=True)
    if status != "finished":
        sys.exit("STOPPED. If this was a usage limit, run the same command again after it resets.")
done = sum(r["status"] == "finished" for r in rows)
print(done, "of 132 finished", "| ALL SESSIONS DONE" if done == 132 else "")

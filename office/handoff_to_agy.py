#!/usr/bin/env python3
"""StopFailure hook (matcher rate_limit): when Claude hits its usage limit, hand the unfinished task to agy.

Reads the hook payload on stdin, builds a brief from the transcript (+ ~/.claude/handoff/<project>.md if
Claude kept one), then starts agy in the background in the same folder. Shows agy on the AI office page.

Off switch: AGY_HANDOFF=0. Model: AGY_MODEL (default gemini-4-neon-medium).
Log + agy's report: ~/.claude/handoff/<project>-<time>.log
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HANDOFF_DIR = Path.home() / ".claude" / "handoff"
OFFICE = "http://127.0.0.1:4317/event"
MODEL = os.environ.get("AGY_MODEL", "gemini-4-neon-medium")


def office(ev):
    try:
        req = urllib.request.Request(OFFICE, json.dumps(ev).encode(), {"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=1)
    except OSError:
        pass  # office not running


def text_of(content):
    if isinstance(content, str):
        return content
    return "\n".join(c.get("text", "") for c in content or [] if c.get("type") == "text")


def brief(transcript, cwd):
    """Last real user requests + Claude's last words, trimmed. Tool calls and system notes are skipped."""
    asks, said = [], []
    try:
        lines = Path(transcript).read_text(errors="ignore").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        msg = d.get("message") or {}
        if d.get("type") == "user" and isinstance(msg.get("content"), str) and not msg["content"].lstrip().startswith("<"):
            asks.append(msg["content"].strip())
        elif d.get("type") == "assistant":
            t = text_of(msg.get("content")).strip()
            if t:
                said.append(t)
    notes = HANDOFF_DIR / f"{Path(cwd).name}.md"
    parts = [
        "Claude Code hit its usage limit in the middle of a task in this folder. You are its assistant and "
        "must continue the unfinished work, not restart it.",
        "## User requests (latest last)\n" + "\n---\n".join(a[:1500] for a in asks[-3:]),
        "## Claude's last messages\n" + "\n---\n".join(s[:1500] for s in said[-4:]),
    ]
    if notes.exists():
        parts.append(f"## Claude's handoff notes ({notes})\n" + notes.read_text(errors="ignore")[:6000])
    parts.append(
        "## Rules\n- Check the files/git diff to see what is already done before changing anything.\n"
        "- Do NOT git push, merge, checkout/switch branches, delete files, or touch .env/credentials.\n"
        "- Do only what is clearly the next step; if unsure, stop and write the question instead.\n"
        "- Finish with a short report in the user's language: what you did, files changed, what is left for Claude."
    )
    return "\n\n".join(parts)


def run(payload):
    """Background part: run agy, then mark it done on the office page."""
    cwd, session = payload["cwd"], payload["session_id"]
    HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
    log = HANDOFF_DIR / f"{Path(cwd).name}-{time.strftime('%Y%m%d-%H%M%S')}.log"
    base = {"session_id": session, "cwd": cwd}
    agent = {**base, "agent_id": f"agy-{int(time.time())}", "agent_type": "agy"}
    office({**base, "hook_event_name": "PreToolUse", "tool_name": "Agent",
            "tool_input": {"subagent_type": "agy", "description": "Claude hết lượt, bàn giao"}})
    office({**agent, "hook_event_name": "SubagentStart"})
    office({**agent, "hook_event_name": "PreToolUse", "tool_name": "agy", "tool_input": {"query": "đang làm tiếp việc của Claude"}})
    prompt = brief(payload.get("transcript_path", ""), cwd)
    with open(log, "w") as out:
        out.write(prompt + "\n\n===== agy =====\n")
        out.flush()
        # prompt must be last: -p swallows the flags after it
        subprocess.run([shutil.which("agy"), "--model", MODEL, "--mode", "accept-edits", "--print-timeout", "1800s", "-p", prompt],
                       cwd=cwd, stdout=out, stderr=subprocess.STDOUT, env={**os.environ, "AGY_OFFICE_SKIP": "1"})
    office({**agent, "hook_event_name": "SubagentStop"})


def main():
    if sys.argv[1:2] == ["--run"]:
        return run(json.loads(sys.argv[2]))
    payload = json.load(sys.stdin)
    if os.environ.get("AGY_HANDOFF") == "0" or not shutil.which("agy") or not payload.get("cwd"):
        return
    # one handoff per session per 30 min, so repeated limit errors don't start several agy runs
    lock = Path("/tmp") / f"agy-handoff-{payload.get('session_id', 'x')}"
    if lock.exists() and time.time() - lock.stat().st_mtime < 1800:
        return
    lock.touch()
    keep = {k: payload.get(k) for k in ("session_id", "cwd", "transcript_path")}
    # detach so agy keeps running after Claude Code exits
    subprocess.Popen([sys.executable, __file__, "--run", json.dumps(keep)], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()

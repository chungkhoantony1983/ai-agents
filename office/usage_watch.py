#!/usr/bin/env python3
"""Usage watcher. Two modes, one file:
  usage_watch.py status  -> statusLine command: reads rate_limits from stdin, saves them, prints "5h 42% · 7d 10%".
  usage_watch.py hook    -> PostToolUse/UserPromptSubmit hook: at >= 90% (USAGE_HANDOVER_PCT) tells Claude, once per
                            session per reset window, to evaluate the work and write the handover for agy.
Hooks get no usage data, so the statusLine is the only source; if it is not set, the hook stays silent.
"""
import json
import os
import sys
import time
from pathlib import Path

DIR = Path.home() / ".claude" / "handoff"
THRESHOLD = float(os.environ.get("USAGE_HANDOVER_PCT", "90"))
STALE = 600  # ignore usage older than 10 minutes


def pct(limits, key):
    return float((limits.get(key) or {}).get("used_percentage") or 0)


def status(data):
    limits = data.get("rate_limits") or {}
    if limits:
        DIR.mkdir(parents=True, exist_ok=True)
        (DIR / "usage.json").write_text(json.dumps({"t": time.time(), "five_hour": pct(limits, "five_hour"),
                                                    "seven_day": pct(limits, "seven_day")}))
        print(f"5h {pct(limits, 'five_hour'):.0f}% · 7d {pct(limits, 'seven_day'):.0f}%")


def hook(data):
    try:
        u = json.loads((DIR / "usage.json").read_text())
    except (OSError, ValueError):
        return
    if time.time() - u["t"] > STALE:
        return
    which = [(n, u[k]) for n, k in (("5h", "five_hour"), ("weekly", "seven_day")) if u[k] >= THRESHOLD]
    if not which:
        return
    flag = DIR / f".warned-{data.get('session_id', 'x')}"
    if flag.exists() and time.time() - flag.stat().st_mtime < 5 * 3600:
        return
    flag.touch()
    used = ", ".join(f"{n} {p:.0f}%" for n, p in which)
    msg = (f"[usage {used}, at or over {THRESHOLD:.0f}%] Claude is about to hit its limit. Now, in this turn: "
           "1) judge what is done, what remains and what is safe for agy (mechanical, clear output; no push, merge, "
           "branch change, delete or .env); 2) write or update ~/.claude/handoff/<project folder>.md with goal, done, "
           "remaining (ordered, each with files and how to check), decisions already made, traps; 3) say in one "
           "line that the handover is ready, then continue the current step only. The StopFailure hook starts agy "
           "when the limit hits.")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": data.get("hook_event_name", "PostToolUse"),
                                             "additionalContext": msg}}))


if __name__ == "__main__":
    try:
        data = json.load(sys.stdin)
    except ValueError:
        data = {}
    {"status": status, "hook": hook}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda d: None)(data)

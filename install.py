#!/usr/bin/env python3
"""Link shared agents/skills into Claude Code and register the AI-office hooks.

  python3 install.py                  # ~/.claude (all projects) + office hooks
  python3 install.py --project DIR    # only DIR/.claude, no hooks
  python3 install.py --no-hooks       # links only
  python3 install.py --agy-only       # only the Antigravity office hook (~/.gemini/config/hooks.json)
  python3 install.py --uninstall      # remove our links and hooks (add --project DIR for a project)

Files are symlinks, so `git pull` in this repo updates every project at once.
A project's own .claude/agents/<name>.md wins over the shared one with the same name.
"""
import json
import shutil
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent
HOOK_URL = "http://127.0.0.1:4317/event"
HOOK_EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "SubagentStart", "SubagentStop",
               "Notification", "Stop", "SessionEnd"]
# Fails silently in <1s when the office server is not running, so Claude Code is never slowed down.
HOOK_CMD = f"curl -s -m 1 -X POST -H 'Content-Type: application/json' --data-binary @- {HOOK_URL} >/dev/null 2>&1 || true"
# When Claude hits its usage limit (StopFailure/rate_limit), agy continues the task.
HANDOFF_CMD = f"python3 '{REPO / 'office' / 'handoff_to_agy.py'}'"
MARKERS = (HOOK_URL, "handoff_to_agy.py", "usage_watch.py")
USAGE = f"python3 '{REPO / 'office' / 'usage_watch.py'}'"


def links(target):
    for src in sorted((REPO / "agents").glob("*.md")):
        yield src, target / "agents" / src.name
    for src in sorted(p for p in (REPO / "skills").iterdir() if p.is_dir()):
        yield src, target / "skills" / src.name


def ours(path):
    return path.is_symlink() and REPO in path.resolve().parents


def link_all(target, remove):
    for src, dst in links(target):
        if remove:
            if ours(dst):
                dst.unlink()
                print("removed", dst)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if ours(dst):
            dst.unlink()
        elif dst.exists() or dst.is_symlink():
            print(f"skip {dst}: already exists and is not ours (project/own version wins)")
            continue
        dst.symlink_to(src)
        print("linked", dst, "->", src)


def hooks(remove):
    path = Path.home() / ".claude" / "settings.json"
    settings = json.loads(path.read_text()) if path.exists() else {}
    if path.exists():
        shutil.copy(path, path.with_name(f"settings.json.bak-{int(time.time())}"))
    all_hooks = settings.setdefault("hooks", {})
    for event in HOOK_EVENTS + ["StopFailure", "PostToolUse"]:
        groups = [g for g in all_hooks.get(event, [])
                  if not any(m in h.get("command", "") for h in g.get("hooks", []) for m in MARKERS)]
        if not remove and event == "StopFailure":
            groups.append({"matcher": "rate_limit", "hooks": [{"type": "command", "command": HANDOFF_CMD, "timeout": 10}]})
        elif not remove:
            if event != "PostToolUse":
                groups.append({"hooks": [{"type": "command", "command": HOOK_CMD, "timeout": 3}]})
        if not remove and event in ("PostToolUse", "UserPromptSubmit"):
            groups.append({"hooks": [{"type": "command", "command": USAGE + " hook", "timeout": 3}]})
        if groups:
            all_hooks[event] = groups
        else:
            all_hooks.pop(event, None)
    if not all_hooks:
        settings.pop("hooks")
    # statusLine is the only place Claude Code exposes rate_limits; leave an existing one alone
    if remove and USAGE in settings.get("statusLine", {}).get("command", ""):
        settings.pop("statusLine")
    elif not remove and "statusLine" not in settings:
        settings["statusLine"] = {"type": "command", "command": USAGE + " status"}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(path)
    print(("removed" if remove else "added"), "office hooks in", path)


def agy_hooks(remove):
    """Antigravity's global hooks.json: report-only events, so agy's permissions are untouched."""
    gemini = Path.home() / ".gemini"
    if not gemini.is_dir():
        return
    path = gemini / "config" / "hooks.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    if path.exists():
        shutil.copy(path, path.with_name(f"hooks.json.bak-{int(time.time())}"))
    data.pop("ai-office", None)
    if not remove:
        run = {"type": "command", "command": f"python3 '{REPO / 'office' / 'agy_hook.py'}'", "timeout": 3}
        data["ai-office"] = {"PreInvocation": [run], "PostToolUse": [{"matcher": "*", "hooks": [run]}], "Stop": [run]}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)
    print(("removed" if remove else "added"), "office hooks in", path)


def main(argv):
    remove = "--uninstall" in argv
    if "--agy-only" in argv:
        return agy_hooks(remove)
    if "--project" in argv:
        target = Path(argv[argv.index("--project") + 1]).expanduser().resolve() / ".claude"
        link_all(target, remove)
        return
    link_all(Path.home() / ".claude", remove)
    if "--no-hooks" not in argv:
        hooks(remove)
        agy_hooks(remove)


if __name__ == "__main__":
    main(sys.argv[1:])

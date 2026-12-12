#!/usr/bin/env python3
"""Antigravity (agy) hook: report what agy is doing to the AI office. Report only.

Registered for PreInvocation, PostToolUse and Stop by install.py. PreToolUse is left out on purpose:
its output decides permissions. Always answers {} so agy behaves exactly as without the hook.
"""
import json
import os
import sys
import urllib.request

OFFICE = "http://127.0.0.1:4317/event"


def convert(p):
    """agy hook payload -> the office's (Claude-style) event."""
    paths = p.get("workspacePaths") or []
    key = "agy-" + str(p.get("conversationId", "?"))
    ev = {"session_id": key, "agent_id": key, "agent_type": "agy",
          "cwd": (paths[0] if paths else p.get("cwd", "")), "model": p.get("modelName", "")}
    if ev["model"] == "auto":
        ev["model"] = ""
    kind = p.get("hookEventName")
    if kind == "Stop":
        return {**ev, "hook_event_name": "Stop"}
    call = p.get("toolCall") or {}
    args = call.get("args") or {}
    # only names and short targets leave agy, never file contents or prompts
    target = next((str(args[k]) for k in ("TargetFile", "AbsolutePath", "DirectoryPath", "SearchPath") if args.get(k)), "")
    inp = {"file_path": target} if target else {}
    return {**ev, "hook_event_name": "PreToolUse", "tool_name": call.get("name") or "đang suy nghĩ", "tool_input": inp}


def main():
    try:
        payload = json.load(sys.stdin)
        # the Claude handoff already shows its own agy desk
        if os.environ.get("AGY_OFFICE_SKIP") != "1":
            req = urllib.request.Request(OFFICE, json.dumps(convert(payload)).encode(),
                                         {"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=1)
    except Exception:  # a report must never break agy: office off, odd payload
        pass
    print("{}")


def selftest():
    e = convert({"conversationId": "c", "workspacePaths": ["/p/x"], "modelName": "auto", "hookEventName": "PostToolUse",
                 "toolCall": {"name": "write_to_file", "args": {"TargetFile": "/p/x/a.py", "CodeContent": "SECRET"}}})
    assert e["agent_type"] == "agy" and e["tool_input"] == {"file_path": "/p/x/a.py"} and "SECRET" not in json.dumps(e)
    assert convert({"conversationId": "c", "hookEventName": "Stop"})["hook_event_name"] == "Stop"
    print("selftest ok")


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else main()

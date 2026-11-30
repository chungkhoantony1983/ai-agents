#!/usr/bin/env python3
"""Write the AI office's current agents to a JSON file, for the phone artifact's office/now document.

python3 office/snapshot.py OUT.json   (prints the number of agents; 0 agents if the office server is off)
"""
import datetime
import json
import sys
import urllib.request

import projects

out = sys.argv[1]
agents, log = [], []
try:
    with urllib.request.urlopen("http://127.0.0.1:4317/stream", timeout=3) as r:
        line = r.readline().decode()  # first SSE line is the snapshot
    data = json.loads(line.split("data: ", 1)[1])
    agents = [{k: a.get(k) or "" for k in ("key", "project", "role", "status", "action", "model", "with", "t")} for a in data["agents"]]
    log = [{k: e.get(k) or "" for k in ("key", "project", "role", "action", "t")} for e in data["log"][-40:]]
except (OSError, ValueError, IndexError, KeyError):
    pass
with open(out, "w") as f:
    json.dump({"updatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(), "agents": agents, "log": log, "projects": projects.collect()}, f, ensure_ascii=False)
print(len(agents))

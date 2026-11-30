#!/usr/bin/env python3
"""Projects the office counts as running: git folders under ~/Documents/project, plus the owner's GitHub repos.

Local data (last commit, worktrees) always works; GitHub data (description, open PRs, repos not cloned here)
is added when `gh` can reach GitHub. python3 office/projects.py prints the JSON list.
"""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(os.environ.get("PROJECTS_DIR", Path.home() / "Documents" / "project"))
OWNER = os.environ.get("GITHUB_OWNER", "chungkhoantony1983")


def run(*cmd, cwd=None):
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def repo_url(remote):
    """https://github.com/<owner>/<name> for a GitHub remote, else ''."""
    r = remote.removesuffix(".git").replace("git@github.com:", "https://github.com/")
    return r if r.startswith("https://github.com/") else ""


def collect():
    projects = {}
    for d in sorted(p for p in ROOT.iterdir() if (p / ".git").exists()):
        url = repo_url(run("git", "remote", "get-url", "origin", cwd=d))
        last = run("git", "log", "-1", "--format=%cI%x09%s", cwd=d).split("\t", 1)
        worktrees = run("git", "worktree", "list", "--porcelain", cwd=d).count("worktree ") - 1
        projects[url or str(d)] = {
            "name": d.name, "repo": url.rsplit("/", 1)[-1] if url else "", "url": url, "local": True,
            "lastCommit": last[0] if last[0] else "", "lastMessage": last[1][:120] if len(last) > 1 else "",
            "worktrees": max(worktrees, 0), "description": "", "private": None, "openPRs": None,
        }
    listing = run("gh", "repo", "list", OWNER, "--limit", "100", "--no-archived",
                  "--json", "name,description,pushedAt,url,isPrivate")
    if listing:
        for r in json.loads(listing):
            p = projects.setdefault(r["url"], {"name": r["name"], "repo": r["name"], "url": r["url"], "local": False,
                                               "lastCommit": r["pushedAt"], "lastMessage": "", "worktrees": 0})
            p.update(description=(r.get("description") or "")[:200], private=r["isPrivate"], openPRs=0)
        prs = run("gh", "search", "prs", "--owner", OWNER, "--state", "open", "--limit", "200", "--json", "repository")
        for pr in json.loads(prs or "[]"):
            url = f"https://github.com/{pr['repository']['nameWithOwner']}"
            if url in projects:
                projects[url]["openPRs"] = (projects[url].get("openPRs") or 0) + 1
    return sorted(projects.values(), key=lambda p: p["lastCommit"], reverse=True)


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=1))

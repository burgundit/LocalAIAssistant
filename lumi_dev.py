"""Local shared task leases for Claude/Codex sibling Git worktrees.

Leases are cooperative, PC-local, expire automatically and never push or delete
Git state. Cross-machine ownership still requires the project's issue/PR flow.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from lumi_queue import home


class Conflict(ValueError):
    pass


def repository_key(root: Path) -> str:
    value = subprocess.run(
        ["git", "-C", str(root.resolve()), "rev-parse", "--path-format=absolute",
         "--git-common-dir"], capture_output=True, check=True, timeout=15,
    ).stdout.decode("utf-8").strip()
    return hashlib.sha256(os.path.normcase(str(Path(value).resolve())).encode()).hexdigest()


def normalize(paths: list[str]) -> tuple[str, ...]:
    if not paths or len(paths) > 100:
        raise ValueError("Specify 1–100 relative file/directory scopes")
    result = set()
    for name in paths:
        if not isinstance(name, str) or not name or "\x00" in name or len(name) > 512:
            raise ValueError("Invalid scope")
        path = PurePosixPath(name.replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts or ":" in name or "*" in name:
            raise ValueError("Use repository-relative paths, or '.' for the entire repo")
        # Case-insensitive comparison is conservative across Windows and Linux.
        result.add(str(path).casefold())
    return tuple(sorted(result))


def overlap(a: str, b: str) -> bool:
    return a == "." or b == "." or a == b or a.startswith(b + "/") or b.startswith(a + "/")


@contextmanager
def connection():
    file = home() / "work-leases.sqlite"
    fd = os.open(file, os.O_CREAT | os.O_WRONLY, 0o600)
    os.close(fd)
    if os.name != "nt":
        file.chmod(0o600)
    db = sqlite3.connect(file, timeout=10, isolation_level=None)
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS leases(
                   repo TEXT NOT NULL, token TEXT PRIMARY KEY, agent TEXT NOT NULL,
                   task TEXT NOT NULL, paths TEXT NOT NULL, until REAL NOT NULL)""")
        yield db
    finally:
        db.close()


def claim(root: Path, agent: str, task: str, paths: list[str], minutes: int = 60):
    if agent not in {"claude", "codex", "human"} or not task or len(task) > 160:
        raise ValueError("Use a recognized agent and short issue/task identifier")
    if not 1 <= minutes <= 240:
        raise ValueError("Lease duration must be 1–240 minutes")
    scopes = normalize(paths)
    repo = repository_key(root)
    now = time.time()
    token = secrets.token_urlsafe(32)
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM leases WHERE until<=?", (now,))
        for other_agent, other_task, stored in db.execute(
            "SELECT agent,task,paths FROM leases WHERE repo=?", (repo,)
        ):
            if any(overlap(a, b) for a in scopes for b in json.loads(stored)):
                raise Conflict(f"Conflicting lease: {other_agent} / {other_task}")
        until = now + 60 * minutes
        db.execute("INSERT INTO leases VALUES(?,?,?,?,?,?)",
                   (repo, token, agent, task, json.dumps(scopes), until))
        db.execute("COMMIT")
    return {"token": token, "agent": agent, "task": task, "paths": scopes, "expires_at": until}


def status(root: Path):
    repo = repository_key(root)
    with connection() as db:
        rows = db.execute("SELECT agent,task,paths,until FROM leases WHERE repo=? AND until>? ORDER BY until",
                          (repo, time.time())).fetchall()
    return [{"agent": a, "task": task, "paths": json.loads(paths), "expires_at": until}
            for a, task, paths, until in rows]


def release(root: Path, token: str):
    with connection() as db:
        result = db.execute("DELETE FROM leases WHERE repo=? AND token=?", (repository_key(root), token))
        return {"released": result.rowcount == 1}


def tools():
    """Discover free local tools; never download or execute third-party code."""
    return {name: bool(shutil.which(name)) for name in
            ("git", "rg", "gitleaks", "ruff", "node", "python", "ollama", "gh")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", type=Path, default=Path("."))
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("claim")
    c.add_argument("--agent", choices=["claude", "codex", "human"], required=True)
    c.add_argument("--task", required=True)
    c.add_argument("--scope", action="append", required=True)
    c.add_argument("--minutes", type=int, default=60)
    sub.add_parser("status")
    r = sub.add_parser("release")
    r.add_argument("--token", required=True)
    sub.add_parser("tools")
    a = parser.parse_args()
    try:
        if a.command == "claim":
            value = claim(a.path, a.agent, a.task, a.scope, a.minutes)
        elif a.command == "status":
            value = status(a.path)
        elif a.command == "release":
            value = release(a.path, a.token)
        else:
            value = tools()
        print(json.dumps(value, ensure_ascii=False))
    except (OSError, subprocess.SubprocessError, sqlite3.Error, ValueError) as error:
        parser.exit(2, f"{error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

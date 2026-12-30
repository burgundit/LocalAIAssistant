"""Project profiles, Git diff scope, local incremental score cache, and test adapters."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import local_assistant as la
from lumi_queue import home

from lumi_scope import PROFILES, profile


def git(root,*args):
    return subprocess.run(["git","-C",str(root),"-c","core.fsmonitor=false",*args],
                          check=True,capture_output=True,timeout=20).stdout


def changed_paths(root,base):
    if not isinstance(base,str) or not base or len(base)>200:
        raise ValueError("Invalid base")
    root=Path(root).resolve()
    # A subfolder must not silently expand the search into its parent repo.
    top=Path(os.fsdecode(git(root,"rev-parse","--show-toplevel")).strip()).resolve()
    if top!=root:
        raise ValueError("Diff analysis requires the repository root")
    rev=git(root,"rev-parse","--verify","--end-of-options",base+"^{commit}").decode().strip()
    data=git(root,"diff","--no-ext-diff","--no-renames","--name-only","-z",rev,"--")
    data+=git(root,"ls-files","--others","--exclude-standard","-z")
    return {os.fsdecode(x).replace(os.sep,"/") for x in data.split(b"\0") if x}


class ScoreCache:
    """Persist only hashes, relevance and estimated token counts, no source text."""
    def __init__(self,root):
        namespace=hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()
        directory=home()/"index";directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.db=sqlite3.connect(directory/(namespace+".sqlite"),timeout=5)
        self.db.execute("CREATE TABLE IF NOT EXISTS scores(k TEXT PRIMARY KEY,s INT,t INT,last REAL)")
        self.hits=0
        self.misses=0

    def score(self,relative,text,terms):
        # Full bytes digest detects same-length changes and preserved mtimes.
        key=hashlib.sha256(json.dumps(["v1",relative,terms,hashlib.sha256(text.encode()).hexdigest()],
                                      ensure_ascii=False).encode()).hexdigest()
        row=self.db.execute("SELECT s,t FROM scores WHERE k=?",(key,)).fetchone()
        if row:
            self.hits+=1
            self.db.execute("UPDATE scores SET last=? WHERE k=?",(time.time(),key))
            return tuple(row)
        self.misses+=1
        values=(la.score_file(relative,text,terms),la.estimate_tokens(text))
        self.db.execute("INSERT OR REPLACE INTO scores VALUES(?,?,?,?)",(key,*values,time.time()))
        return values

    def close(self):
        self.db.execute("DELETE FROM scores WHERE k IN (SELECT k FROM scores ORDER BY last DESC,k LIMIT -1 OFFSET 20000)")
        self.db.commit();self.db.close()


def checked_path(root,relative):
    if not isinstance(relative,str) or not relative or Path(relative).is_absolute():
        raise ValueError("Use a relative project path")
    root=Path(root).resolve()
    path=(root/relative).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Test target outside configured project")
    return path


def project_test(root,entry,*,approved,base=None,release=False):
    """Explicit local-only adapter for trusted project tests. No remote jobs."""
    if approved is not True:
        raise ValueError("Local project test execution requires explicit approval")
    kind=entry.get("profile")
    plan = None
    if base is not None:
        from lumi_impact import plan as impact_plan
        plan = impact_plan(root,entry,base,release=release)
        if plan["mode"]=="skip":
            return {"profile":kind,"mode":"skip","passed":None,"seconds":0,
                    "reason":plan["reason"],"test_count":0}
    if kind=="web-game":
        files=plan["tests"] if plan is not None else entry.get("node_tests")
        if not isinstance(files,list) or not files or len(files)>30:
            raise ValueError("Configure node_tests with trusted relative file paths")
        paths=[checked_path(root,f) for f in files]
        if any(p.suffix not in {".js",".mjs",".cjs"} for p in paths):
            raise ValueError("Only JavaScript test files allowed")
        cmd=["node","--test",*map(str,paths)]
    elif kind=="canon":
        path=checked_path(root,entry.get("validator"))
        if path.suffix!=".py":
            raise ValueError("Expected a Python validator")
        cmd=[sys.executable,str(path)]
    elif kind=="unity":
        path=checked_path(root,entry.get("dotnet_test_project"))
        if path.suffix!=".csproj":
            raise ValueError("Expected a configured .csproj test project")
        # Deliberately does not claim to run Unity Edit/Play Mode.
        cmd=["dotnet","test",str(path),"--no-restore"]
    else:
        raise ValueError("No test adapter for this profile")
    start=time.monotonic()
    proc=subprocess.run(cmd,cwd=root,check=False,timeout=600,capture_output=True,text=True,errors="replace")
    return {"profile":kind,"exit_code":proc.returncode,"passed":proc.returncode==0,
            "mode":plan["mode"] if plan else "full","test_count":len(files) if kind=="web-game" else 1,
            "seconds":round(time.monotonic()-start,2)}


def read_handoff(entry):
    """Read only an explicitly configured private issue. Never update GitHub."""
    import re
    repo=entry.get("github","")
    number=entry.get("handoff_issue")
    expected=entry.get("handoff_id")
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",repo)
            or type(number) is not int or number<=0 or type(expected) is not int or expected<=0):
        raise ValueError("Configure repo, handoff_issue and handoff_id")
    def get(suffix):
        result=subprocess.run(["gh","api","--hostname","github.com","--method","GET",
                               f"repos/{repo}{suffix}"],capture_output=True,check=True,
                              text=True,encoding="utf-8",timeout=30)
        return json.loads(result.stdout)
    repository=get("")
    issue=get(f"/issues/{number}")
    if (repository.get("private") is not True or repository.get("full_name","").lower()!=repo.lower()
            or issue.get("id")!=expected or issue.get("number")!=number or issue.get("state")!="open"
            or issue.get("title")!="[AI 인수인계] Claude · Codex 작업 현황"):
        raise ValueError("Handoff identity or privacy check failed")
    body=issue.get("body") or ""
    start,end="<!-- handoff-v1:start -->","<!-- handoff-v1:end -->"
    if body.count(start)!=1 or body.count(end)!=1 or body.index(start)>body.index(end):
        raise ValueError("Handoff markers invalid")
    head=get("/commits/main")["sha"]
    return {"main_head":head,"handoff_url":issue.get("html_url"),
            "body":body,"note":"Read-only source data; compare with main before work."}

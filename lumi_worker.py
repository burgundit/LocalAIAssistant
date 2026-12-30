"""Allowlisted local-only job worker and read-only repository integration."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from cryptography.exceptions import InvalidTag
import local_assistant as la
import lumi_hybrid as hybrid
from lumi_crypto import open_envelope, seal
from lumi_queue import home, Storage

ALIAS=re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
REPO=re.compile(r"^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$")


class RetryLater(Exception):
    pass


def config():
    p=home()/"config.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def project(cfg,alias,remote):
    if not isinstance(alias,str) or not ALIAS.fullmatch(alias):
        raise ValueError("Invalid project alias")
    entry=cfg.get("projects",{}).get(alias)
    if not isinstance(entry,dict) or (remote and entry.get("allow_remote_read") is not True):
        raise ValueError("Project not allowlisted for this worker")
    root=Path(entry["path"]).expanduser().resolve(strict=True)
    if not root.is_dir() or root==Path(root.anchor) or root==Path.home().resolve():
        raise ValueError("Invalid project directory")
    return root,entry


def git(root,*args):
    return subprocess.run(["git","-C",str(root),*args],check=True,capture_output=True,
                          text=True,encoding="utf-8",errors="replace",timeout=15).stdout


def git_snapshot(root,entry):
    # Fixed read-only git commands. No shell and no repository-supplied commands.
    head=git(root,"rev-parse","HEAD").strip()
    changes=git(root,"-c","core.fsmonitor=false","status","--porcelain=v1","-z","--untracked-files=no")
    result={"head":head,"tracked_changes":bool(changes)}
    repo=entry.get("github")
    if repo:
        if not isinstance(repo,str) or not REPO.fullmatch(repo) or not shutil.which("gh"):
            result["github"]="unavailable"
        else:
            try:
                proc=subprocess.run(["gh","api","--hostname","github.com","--method","GET",
                                     f"repos/{repo}/pulls?state=open&per_page=100",
                                     "--paginate","--jq","length"],
                                    check=True,capture_output=True,text=True,timeout=30)
                result["github_open_prs"]=sum(int(x) for x in proc.stdout.splitlines())
            except (subprocess.SubprocessError,ValueError,OSError):
                result["github"]="unavailable"
    return result


def question(job):
    text=job.get("question")
    if not isinstance(text,str) or not 1<=len(text)<=12_000:
        raise ValueError("Invalid question")
    return text


def run_job(job,cfg,*,remote=False,storage=None):
    if not isinstance(job,dict):
        raise ValueError("Invalid job")
    allowed={"kind","project","question","model","no_model"}
    if set(job)-allowed:
        raise ValueError("Unknown job fields")
    kind=job.get("kind")
    # Remote jobs cannot select a provider/model or enable cloud execution.
    model=cfg.get("model",la.DEFAULTS["model"])
    if "model" in job and job["model"] != model:
        raise ValueError("Model is controlled by PC configuration")
    if kind=="doctor":
        return {"ready":hybrid.local_ready(model)}
    if kind=="handoff":
        root,entry=project(cfg,job.get("project"),remote)
        from lumi_projects import read_handoff
        return read_handoff(entry)
    if kind=="github":
        root,entry=project(cfg,job.get("project"),remote)
        return git_snapshot(root,entry)
    if kind=="ask":
        if remote and cfg.get("allow_remote_ask") is not True:
            raise ValueError("Remote ask disabled")
        if not hybrid.local_ready(model):
            raise RetryLater()
        prompt=question(job)
        response=la.ollama_request("/api/generate",{"model":model,"prompt":prompt,"stream":False,
                                     "options":{"num_predict":1000,"num_ctx":la.context_size(prompt,1000)}})
        if storage:
            storage.record("local_ask",input_tokens=response.get("prompt_eval_count"),
                           output_tokens=response.get("eval_count"))
        return {"content":response["response"][:24_000],"mode":"local_ask"}
    if kind=="pack":
        root,entry=project(cfg,job.get("project"),remote)
        no_model=job.get("no_model",False)
        if type(no_model) is not bool:
            raise ValueError("Invalid extract flag")
        # Local worker output and cache stay outside the repository. This also
        # prevents project configuration from directing worker output elsewhere.
        output=home()/"packs"/job["project"]/"context-pack.md"
        result=hybrid.build(root,question(job),model=model,no_model=no_model,
                            output=output,worker=True,profile_name=entry.get("profile","default"),incremental=True)
        m=result.metrics()
        if storage:
            storage.record(result.mode,m["legacy_pack_estimated_tokens"],
                           m["delivered_estimated_tokens"],cache_hit=m["cache_hit"])
        return {"content":result.wire_content()[:60_000],"metrics":m}
    raise ValueError("Unsupported job type")


def work_once(queue,key,cfg,*,remote=False,storage=None,lease_seconds=90):
    job=queue.claim(lease_seconds)
    if job is None:
        return False
    stopped=threading.Event()
    lost=threading.Event()

    def heartbeat():
        while not stopped.wait(lease_seconds/3):
            try:
                if not queue.renew(job["id"],job["lease"],lease_seconds):
                    lost.set()
                    return
            except (OSError,ValueError):
                lost.set()
                return

    thread=threading.Thread(target=heartbeat,daemon=True)
    thread.start()
    result=None
    retry=False
    failed=False
    try:
        try:
            payload=open_envelope(job["id"],"job",job["payload"],key)
            value=run_job(payload,cfg,remote=remote,storage=storage)
            result=seal(job["id"],"result",value,key)
        except (RetryLater,OSError):
            retry=True
        except (InvalidTag,ValueError,TypeError,KeyError,LookupError,subprocess.SubprocessError):
            # Do not return sensitive exception text, path or settings to a relay.
            failed=True
            result=seal(job["id"],"result",{"error":"job rejected or unavailable"},key)
        if not lost.is_set():
            queue.finish(job["id"],job["lease"],result=result,retry=retry,failed=failed)
        return True
    finally:
        stopped.set()
        thread.join(timeout=1)


def loop(queue,key,cfg,*,remote=False,storage=None,interval=5):
    while True:
        try:
            worked=work_once(queue,key,cfg,remote=remote,storage=storage)
        except (OSError,TimeoutError):
            worked=False
        if not worked:
            time.sleep(interval)

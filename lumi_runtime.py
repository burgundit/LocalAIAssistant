"""Lumi local and encrypted remote job CLI. All paid calls require local approval."""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import platform
import re
import secrets
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import local_assistant as la
import lumi_benchmark
import lumi_cloud
import lumi_worker
import lumi_hybrid as hybrid
import lumi_projects as projects
from lumi_crypto import new_key, seal, open_envelope
from lumi_queue import home, Storage, valid_id
from lumi_transport import Client, server


def create_private(path,value):
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    try:
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd,"w",encoding="utf-8") as f:
        json.dump(value,f,ensure_ascii=False,indent=2)
    return True


def init():
    directory=home()
    if create_private(directory/"secrets.json",{"queue_key":new_key(),
                       "client_token":secrets.token_urlsafe(48),"worker_token":secrets.token_urlsafe(48)}):
        created=True
    else:
        created=False
    create_private(directory/"config.json",{"model":la.DEFAULTS["model"],"projects":{},
                   "allow_remote_ask":False,"cloud":{"enabled":False,"provider":"","model":""},
                   "relay_url":"","wake":{}})
    return {"initialized":True,"new_secrets":created,
            "note":"Secrets remain in your user profile. Never commit/share them in chat."}


def private_settings():
    p=home()/"secrets.json"
    values=json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    return {"queue_key":os.environ.get("LUMI_QUEUE_KEY") or values.get("queue_key"),
            "client_token":os.environ.get("LUMI_CLIENT_TOKEN") or values.get("client_token"),
            "worker_token":os.environ.get("LUMI_WORKER_TOKEN") or values.get("worker_token")}


def queue_access(remote,role="client"):
    cfg=lumi_worker.config()
    creds=private_settings()
    if not creds["queue_key"]:
        raise ValueError("Run init first")
    store=Storage(home()/"runtime.sqlite")
    if remote:
        url=os.environ.get("LUMI_RELAY_URL") or cfg.get("relay_url")
        if not url:
            raise ValueError("Configure relay_url")
        q=Client(url,creds[role+"_token"])
    else:
        q=store
    return q,creds["queue_key"],cfg,store


def submit(q,key,payload,job_id=None,*,remote=False):
    jid=valid_id(job_id) if job_id else str(uuid.uuid4())
    outbox=home()/"outbox"/("remote" if remote else "local")/(jid+".json")
    # Preserve encrypted envelope and exact retry identity across network loss.
    if outbox.is_file():
        wrapped=json.loads(outbox.read_text(encoding="utf-8"))["payload"]
        if payload is not None and open_envelope(jid,"job",wrapped,key)!=payload:
            raise ValueError("Existing id belongs to another job")
    else:
        if payload is None:
            raise ValueError("No saved submission")
        wrapped=seal(jid,"job",payload,key)
        if not create_private(outbox,{"payload":wrapped}):
            raise ValueError("Concurrent submission; retry this id")
    try:
        state=q.submit(jid,wrapped)
    except OSError:
        raise RuntimeError("Submission outcome unknown; retry --id "+jid) from None
    return {"id":jid,"state":state}


def wake(cfg,name):
    item=cfg.get("wake",{}).get(name)
    if not isinstance(item,dict) or item.get("enabled") is not True:
        raise ValueError("Wake target not enabled locally")
    mac=item.get("mac","").replace(":","").replace("-","")
    if not re.fullmatch("[0-9a-fA-F]{12}",mac):
        raise ValueError("Invalid MAC")
    ip=ipaddress.IPv4Address(item.get("broadcast",""))
    if not (ip.is_private and not ip.is_loopback and not ip.is_unspecified) and int(ip)!=0xffffffff:
        raise ValueError("Wake requires configured private LAN broadcast address")
    packet=b"\xff"*6+bytes.fromhex(mac)*16
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
        for _ in range(3):
            sock.sendto(packet,(str(ip),9))
    return {"sent":3,"note":"Magic packets sent; actual wake must be confirmed by doctor."}


def doctor(cfg):
    return {"os":platform.system(),"python":platform.python_version(),
            "ollama_ready":hybrid.local_ready(cfg.get("model",la.DEFAULTS["model"])),
            "projects_configured":len(cfg.get("projects",{})),
            "relay_configured":bool(cfg.get("relay_url") or os.environ.get("LUMI_RELAY_URL")),
            "cloud_enabled":cfg.get("cloud",{}).get("enabled") is True}


def emit(value):
    print(json.dumps(value,ensure_ascii=False,indent=2))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    sub.add_parser("init")
    sub.add_parser("doctor")
    s=sub.add_parser("health");s.add_argument("--remote",action="store_true")
    sub.add_parser("metrics")
    sub.add_parser("dashboard")
    s=sub.add_parser("project-test");s.add_argument("project");s.add_argument("--approve",action="store_true")
    s.add_argument("--base");s.add_argument("--release",action="store_true")
    s=sub.add_parser("test-plan");s.add_argument("project");s.add_argument("--base",default="HEAD");s.add_argument("--release",action="store_true")
    s=sub.add_parser("security-scan");s.add_argument("project");s.add_argument("--base",default="HEAD");s.add_argument("--require-gitleaks",action="store_true")
    s=sub.add_parser("handoff");s.add_argument("project")
    b=sub.add_parser("budget"); b.add_argument("--set",type=int)
    s=sub.add_parser("submit"); s.add_argument("--kind",choices=["doctor","pack","ask","github","handoff"])
    s.add_argument("--project"); s.add_argument("--question"); s.add_argument("--no-model",action="store_true")
    s.add_argument("--id"); s.add_argument("--remote",action="store_true")
    s=sub.add_parser("status"); s.add_argument("id"); s.add_argument("--remote",action="store_true")
    s=sub.add_parser("worker"); s.add_argument("--remote",action="store_true"); s.add_argument("--once",action="store_true")
    s=sub.add_parser("relay");s.add_argument("--host",default="127.0.0.1");s.add_argument("--port",type=int,default=8765)
    s.add_argument("--cert");s.add_argument("--key");s.add_argument("--db",type=Path)
    s=sub.add_parser("prune");s.add_argument("--days",type=int,default=30);s.add_argument("--relay-db",type=Path)
    s=sub.add_parser("wake");s.add_argument("target")
    s=sub.add_parser("benchmark");s.add_argument("--model");s.add_argument("--paid",action="store_true")
    s.add_argument("--approve-cloud",action="store_true");s.add_argument("--public-text",action="store_true")
    s=sub.add_parser("dispatch");s.add_argument("--urgent",action="store_true")
    s.add_argument("--approve-cloud",action="store_true");s.add_argument("--public-text",action="store_true")
    s.add_argument("--requires-cloud",action="store_true");s.add_argument("--remote",action="store_true")
    s=sub.add_parser("cloud"); s.add_argument("--urgent",action="store_true");s.add_argument("--approve-cloud",action="store_true")
    s.add_argument("--public-text",action="store_true");s.add_argument("--max-output",type=int,default=512)
    s=sub.add_parser("reconcile");s.add_argument("id");s.add_argument("--actual",type=int,required=True)
    a=p.parse_args()
    try:
        if a.command=="init":
            emit(init());return 0
        cfg=lumi_worker.config()
        store=Storage(home()/"runtime.sqlite")
        if a.command=="doctor": value=doctor(cfg)
        elif a.command=="metrics": value=store.metrics()
        elif a.command=="dashboard":
            from lumi_dashboard import write_dashboard
            value={"output":str(write_dashboard(store))}
        elif a.command=="project-test":
            root,entry=lumi_worker.project(cfg,a.project,False)
            value=projects.project_test(root,entry,approved=a.approve,base=a.base,release=a.release)
            status="skip" if value["passed"] is None else ("passed" if value["passed"] else "failed")
            store.record_operation("test",status,value["seconds"],value.get("test_count",0))
        elif a.command=="test-plan":
            from lumi_impact import plan
            root,entry=lumi_worker.project(cfg,a.project,False)
            value=plan(root,entry,a.base,release=a.release)
        elif a.command=="security-scan":
            from lumi_security import scan
            root,entry=lumi_worker.project(cfg,a.project,False)
            start=time.monotonic()
            value=scan(root,a.base,require_gitleaks=a.require_gitleaks)
            status={"passed":"passed","findings":"failed"}.get(value["status"],"partial")
            store.record_operation("security",status,time.monotonic()-start,value["checked_text_files"])
        elif a.command=="handoff":
            _,entry=lumi_worker.project(cfg,a.project,False)
            value=projects.read_handoff(entry)
        elif a.command=="budget":
            if a.set is not None: store.budget_set(lumi_cloud.period(),a.set)
            value=store.budget_status(lumi_cloud.period())
        elif a.command=="reconcile":
            value={"settled":store.settle(a.id,a.actual)}
        elif a.command=="prune": value={"deleted":(Storage(a.relay_db) if a.relay_db else store).prune(a.days)}
        elif a.command=="relay":
            # Relay only needs transport credentials, never the encryption key.
            srv=server(Storage(a.db or home()/"relay.sqlite"),a.host,a.port,
                       os.environ.get("LUMI_CLIENT_TOKEN",""),os.environ.get("LUMI_WORKER_TOKEN",""),
                       a.cert,a.key)
            print("Relay running",flush=True);srv.serve_forever();return 0
        elif a.command=="wake": value=wake(cfg,a.target)
        elif a.command=="benchmark":
            if a.paid:
                if not (a.approve_cloud and a.public_text):
                    raise ValueError("Paid benchmark requires explicit approval and public-text flag")
                value=lumi_benchmark.paid_benchmark(store,cfg,approved=True,public_text=True)
            else:
                value=lumi_benchmark.benchmark(a.model or cfg.get("model",la.DEFAULTS["model"]))
                store.record("live_benchmark",value["baseline_input_tokens"],value["compact_input_tokens"])
        elif a.command=="dispatch":
            prompt=sys.stdin.read(12_001)
            if not 0<len(prompt)<=12_000:
                raise ValueError("Invalid question size")
            from lumi_hybrid_policy import Job, Route, route
            ready=hybrid.local_ready(cfg.get("model",la.DEFAULTS["model"]))
            permitted=a.approve_cloud and a.public_text and cfg.get("cloud",{}).get("enabled") is True
            cloud_tokens=lumi_cloud.allowance(prompt,512)
            decision=route(Job(a.requires_cloud,a.urgent,cloud_tokens),local_ready=ready,
                           cloud_authorized=permitted,remaining_tokens=store.budget_status(lumi_cloud.period())["remaining"])
            if decision is Route.LOCAL:
                try:
                    value=lumi_worker.run_job({"kind":"ask","question":prompt},cfg,storage=store)
                    value["route"]="local"
                except (OSError,lumi_worker.RetryLater):
                    decision=route(Job(a.requires_cloud,a.urgent,cloud_tokens),local_ready=False,
                                   cloud_authorized=permitted,remaining_tokens=store.budget_status(lumi_cloud.period())["remaining"])
            if decision is Route.CLOUD:
                value=lumi_cloud.execute(store,cfg,prompt,urgent=a.urgent,approved=a.approve_cloud,public_text=a.public_text)
                value["route"]="cloud"
            elif decision is Route.QUEUE:
                if a.requires_cloud:
                    value={"route":"deferred","reason":"cloud-only task needs explicit approval and budget"}
                else:
                    q,key,_,_=queue_access(a.remote)
                    value=submit(q,key,{"kind":"ask","question":prompt},remote=a.remote)
                    value["route"]="queue"
        elif a.command=="cloud":
            if not (a.urgent and a.approve_cloud and a.public_text):
                raise ValueError("Cloud approval, urgency and public-text flag are required")
            prompt=sys.stdin.read(12_001)
            value=lumi_cloud.execute(store,cfg,prompt,urgent=True,approved=True,
                                     public_text=True,max_output=a.max_output)
        else:
            q,key,cfg,store=queue_access(a.remote,"worker" if a.command=="worker" else "client")
            if a.command=="health":
                value=q.health()
            elif a.command=="submit":
                payload=None
                if a.kind:
                    payload={"kind":a.kind}
                    if a.project: payload["project"]=a.project
                    if a.question: payload["question"]=a.question
                    if a.no_model: payload["no_model"]=True
                value=submit(q,key,payload,a.id,remote=a.remote)
            elif a.command=="status":
                value=q.status(a.id)
                if value and value.get("result"):
                    value["result"]=open_envelope(a.id,"result",value["result"],key)
            else:
                if a.once:
                    value={"worked":lumi_worker.work_once(q,key,cfg,remote=a.remote,storage=store)}
                else:
                    lumi_worker.loop(q,key,cfg,remote=a.remote,storage=store);return 0
        emit(value)
        if a.command=="project-test" and value.get("passed") is False:
            return 1
        if a.command=="security-scan":
            return 1 if value["status"]=="findings" else (0 if value["status"]=="passed" else 2)
        return 0
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as error:
        p.exit(2,str(error)+"\n")
    except KeyboardInterrupt:
        return 130


if __name__=="__main__":
    raise SystemExit(main())

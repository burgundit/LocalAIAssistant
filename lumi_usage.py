"""Opt-in local CLI usage comparison. Only numerical usage counters are retained.

Supports known Claude Code JSONL assistant records and Codex rollout token_count
records. These are recorded tokens, not subscription quota or billing.
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import datetime
from pathlib import Path
from collections import defaultdict

from lumi_queue import home
from local_assistant import atomic_write_text

MAX_LOG=128*1024*1024
MAX_LINE=4*1024*1024
MAX_FILES=50
FIELDS=("input_tokens","cached_input_tokens","cache_creation_tokens","output_tokens")
MAX_COUNTER=10**12


def numeric(value):
    if type(value) is not int or not 0<=value<=MAX_COUNTER:
        raise ValueError("Invalid usage counter")
    return value


def time_value(t):
    try:
        dt=datetime.fromisoformat(t.replace("Z","+00:00"))
        return dt.timestamp() if dt.tzinfo else None
    except (AttributeError,ValueError,OverflowError,OSError):
        return None


def records(path:Path, stats):
    if path.is_symlink() or not path.is_file() or path.suffix.lower()!=".jsonl" or path.stat().st_size>MAX_LOG:
        raise ValueError("Choose regular local JSONL files within the supported size")
    with path.open("rb") as f:
        while True:
            line=f.readline(MAX_LINE+1)
            if not line:
                break
            if len(line)>MAX_LINE:
                stats["skipped_lines"]+=1
                while line and not line.endswith(b"\n"):
                    line=f.readline(MAX_LINE+1)
                continue
            try:
                obj=json.loads(line)
            except (UnicodeError,ValueError):
                stats["skipped_lines"]+=1
                continue
            if isinstance(obj,dict):
                t=time_value(obj.get("timestamp"))
                if t is not None:
                    stats["first"]=min(stats["first"],t);stats["last"]=max(stats["last"],t)
                yield obj


def codex_counter(usage):
    if not isinstance(usage,dict):
        raise ValueError("Usage missing")
    input_=numeric(usage["input_tokens"]);cached=numeric(usage.get("cached_input_tokens",0))
    write=numeric(usage.get("cache_write_input_tokens",0));out=numeric(usage["output_tokens"])
    if cached>input_:
        raise ValueError("Invalid cache counter")
    return (input_,cached,write,out)


def claude_counter(usage):
    direct=numeric(usage["input_tokens"]);read=numeric(usage.get("cache_read_input_tokens",0))
    write=numeric(usage.get("cache_creation_input_tokens",0));out=numeric(usage["output_tokens"])
    return (direct+read+write,read,write,out)


def collect(agent:str, files:list[Path], *, _identities=None):
    if agent not in {"claude","codex"} or not 1<=len(files)<=MAX_FILES:
        raise ValueError("Select 1–50 files and a supported agent")
    resolved=[p.expanduser().absolute() for p in files]
    if len(set(p.resolve() for p in resolved))!=len(resolved):
        raise ValueError("Duplicate log files")
    stats={"skipped_lines":0,"invalid_usage":0,"first":float("inf"),"last":float("-inf")}
    counters={}
    for num,path in enumerate(resolved):
        if agent=="codex":
            session=None; latest=None
            for obj in records(path,stats):
                payload=obj.get("payload")
                if not isinstance(payload,dict): continue
                if obj.get("type")=="session_meta":
                    identifier=payload.get("id")
                    if isinstance(identifier,str) and identifier:
                        session=identifier
                if obj.get("type")!="event_msg" or payload.get("type")!="token_count":
                    continue
                info=payload.get("info")
                if not isinstance(info,dict):continue
                try:
                    val=codex_counter(info.get("total_token_usage"))
                except (KeyError,ValueError,TypeError):
                    stats["invalid_usage"]+=1; continue
                if latest and any(a<b for a,b in zip(val,latest)):
                    stats["invalid_usage"]+=1
                    # A counter regression is not a new billable session.
                    continue
                latest=val
            if latest is not None:
                key=session or f"explicit-file-{num}"
                if session is None and len(files)>1:
                    stats["invalid_usage"]+=1
                old=counters.get(key)
                if old and old!=latest:
                    stats["invalid_usage"]+=1
                counters[key]=max(old or latest,latest,key=lambda x:x[0]+x[3])
        else:
            for obj in records(path,stats):
                if obj.get("type")!="assistant":continue
                msg=obj.get("message")
                if not isinstance(msg,dict) or not isinstance(msg.get("usage"),dict): continue
                key=obj.get("requestId") or msg.get("id")
                if not isinstance(key,str) or not key:
                    stats["invalid_usage"]+=1;continue
                try:
                    val=claude_counter(msg["usage"])
                except (KeyError,ValueError,TypeError):
                    stats["invalid_usage"]+=1;continue
                old=counters.get(key)
                if old and old!=val:
                    # Partial stream snapshots: only the largest reported request
                    # is counted once. Flag ambiguity if counters disagree.
                    if any(a<b for a,b in zip(val,old)) and any(a>b for a,b in zip(val,old)):
                        stats["invalid_usage"]+=1
                counters[key]=max(old or val,val,key=lambda x:x[0]+x[3])
    if _identities is not None:
        _identities.update(k for k in counters if not k.startswith("explicit-file-"))
    sums={field:sum(values[i] for values in counters.values()) for i,field in enumerate(FIELDS)}
    span=round(stats["last"]-stats["first"],3) if math.isfinite(stats["first"]) and math.isfinite(stats["last"]) else None
    return {"agent":agent,"records":len(counters),"logs":len(files),**sums,
            "observed_log_span_seconds":span,
            "skipped_lines":stats["skipped_lines"],"invalid_usage":stats["invalid_usage"],
            "complete":bool(counters) and not stats["invalid_usage"] and not stats["skipped_lines"],
            "basis":"local recorded model counters; not quota, billing or isolated task latency"}


def compare(agent,before,after,*,same_task=False,baseline_seconds=None,optimized_seconds=None):
    if set(p.resolve() for p in before)&set(p.resolve() for p in after):
        raise ValueError("Baseline and optimized logs must be separate files")
    ids_a,ids_b=set(),set()
    a,b=collect(agent,before,_identities=ids_a),collect(agent,after,_identities=ids_b)
    if ids_a & ids_b:
        raise ValueError("Baseline and optimized logs overlap in recorded request/session identities")
    valid=same_task is True and a["complete"] and b["complete"] and a["input_tokens"]>0
    duration=None
    if baseline_seconds is not None or optimized_seconds is not None:
        if not all(type(x) in (int,float) and math.isfinite(x) and x>0 for x in (baseline_seconds,optimized_seconds)):
            raise ValueError("Provide two positive measured durations")
        duration={"baseline_seconds":baseline_seconds,"optimized_seconds":optimized_seconds,
                  "reduction_pct":round(100*(1-optimized_seconds/baseline_seconds),2) if valid else None,
                  "basis":"operator-supplied measured wall times"}
    return {"agent":agent,"baseline":a,"optimized":b,"same_task_attested":same_task,
            "comparison_valid":valid,"input_reduction_pct":round(100*(1-b["input_tokens"]/a["input_tokens"]),2) if valid else None,
            "duration":duration,"note":"Cache read/write counters reported separately. Not subscription allowance."}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    a=sub.add_parser("inspect");a.add_argument("--agent",choices=["claude","codex"],required=True);a.add_argument("files",type=Path,nargs="+")
    a=sub.add_parser("compare");a.add_argument("--agent",choices=["claude","codex"],required=True)
    a.add_argument("--before",type=Path,nargs="+",required=True);a.add_argument("--after",type=Path,nargs="+",required=True)
    a.add_argument("--same-task",action="store_true");a.add_argument("--save",action="store_true")
    a.add_argument("--baseline-seconds",type=float);a.add_argument("--optimized-seconds",type=float)
    a=p.parse_args()
    try:
        if a.command=="inspect": result=collect(a.agent,a.files)
        else:
            result=compare(a.agent,a.before,a.after,same_task=a.same_task,
                           baseline_seconds=a.baseline_seconds,optimized_seconds=a.optimized_seconds)
            if a.save:
                atomic_write_text(home()/f"usage-comparison-{a.agent}.json",json.dumps(result,indent=2))
    except (OSError,ValueError,TypeError):
        p.exit(2,"Usage report unavailable; check supported local files and counters. No transcript was exported.\n")
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0


if __name__=="__main__":
    raise SystemExit(main())

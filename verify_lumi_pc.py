"""One-shot native PC verification. Output only non-sensitive numeric results."""
import argparse
import json
import platform
import os
import tempfile
from pathlib import Path
import re
import subprocess
import sys

import lumi_benchmark
import lumi_hybrid
import lumi_worker
import local_assistant as la
from lumi_queue import home, Storage
from local_assistant import atomic_write_text


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model")
    p.add_argument("--no-live",action="store_true",help="Run only offline checks; not live token verification")
    a=p.parse_args()
    model=a.model or lumi_worker.config().get("model",la.DEFAULTS["model"])
    with tempfile.TemporaryDirectory() as d:
        proc=subprocess.run([sys.executable,"-m","unittest","discover","-q"],
                            capture_output=True,text=True,cwd=Path(__file__).resolve().parent,env={**os.environ,"LUMI_HOME":d})
    match=re.search(r"Ran (\d+) tests?",proc.stderr+"\n"+proc.stdout)
    skipped=re.search(r"skipped=(\d+)",proc.stderr+"\n"+proc.stdout)
    try:
        commit=subprocess.run(["git","rev-parse","HEAD"],cwd=Path(__file__).resolve().parent,
                              check=True,capture_output=True,text=True,timeout=10).stdout.strip()
    except (OSError,subprocess.SubprocessError):
        commit=None
    from lumi_dev import tools
    offline=[]
    with tempfile.TemporaryDirectory() as folder:
        for q,full,compact,expected in lumi_benchmark.cases(Path(folder)):
            offline.append((la.estimate_tokens(q+"\n"+full),la.estimate_tokens(q+"\n"+compact),expected in compact))
    before=sum(r[0] for r in offline);after=sum(r[1] for r in offline)
    report={"os":platform.system(),"python":platform.python_version(),"commit":commit,
            "tool_availability":tools(),
            "offline_estimate":{"cases":len(offline),"evidence_found":sum(r[2] for r in offline),
                                "baseline_estimated_tokens":before,"compact_estimated_tokens":after,
                                "reduction_pct":round(100*(1-after/before),2)},
            "cloud_executed":False,
            "tests_count":int(match.group(1)) if match else None,
            "tests_skipped":int(skipped.group(1)) if skipped else 0,
            "tests_passed":proc.returncode==0,
            "ollama_ready":lumi_hybrid.local_ready(model),"live_benchmark":None}
    if report["ollama_ready"] and report["tests_passed"] and not a.no_live:
        try:
            report["live_benchmark"]=lumi_benchmark.benchmark(model)
            b=report["live_benchmark"]
            Storage(home()/"runtime.sqlite").record("live_benchmark",b["baseline_input_tokens"],b["compact_input_tokens"])
        except (RuntimeError,OSError,ValueError,KeyError):
            report["benchmark_error"]="Live Ollama benchmark failed; inspect local service."
    else:
        report["benchmark_error"]="Live check intentionally skipped." if a.no_live else "Ollama model unavailable or regression tests failed."
    text=json.dumps(report,ensure_ascii=False,indent=2)
    atomic_write_text(home()/"lumi-pc-report.json",text)
    print(text)
    return 0 if report["tests_passed"] and report["live_benchmark"] is not None and report["live_benchmark"].get("reduction_passed") else 2


if __name__=="__main__":
    raise SystemExit(main())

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
    a=p.parse_args()
    model=a.model or lumi_worker.config().get("model",la.DEFAULTS["model"])
    with tempfile.TemporaryDirectory() as d:
        proc=subprocess.run([sys.executable,"-m","unittest","discover","-q"],
                            capture_output=True,text=True,cwd=Path(__file__).resolve().parent,env={**os.environ,"LUMI_HOME":d})
    match=re.search(r"Ran (\d+) tests?",proc.stderr+"\n"+proc.stdout)
    report={"os":platform.system(),"python":platform.python_version(),
            "tests_count":int(match.group(1)) if match else None,
            "tests_passed":proc.returncode==0,
            "ollama_ready":lumi_hybrid.local_ready(model),"live_benchmark":None}
    if report["ollama_ready"] and report["tests_passed"]:
        try:
            report["live_benchmark"]=lumi_benchmark.benchmark(model)
            b=report["live_benchmark"]
            Storage(home()/"runtime.sqlite").record("live_benchmark",b["baseline_input_tokens"],b["compact_input_tokens"])
        except (RuntimeError,OSError,ValueError,KeyError):
            report["benchmark_error"]="Live Ollama benchmark failed; inspect local service."
    else:
        report["benchmark_error"]="Ollama model unavailable or regression tests failed."
    text=json.dumps(report,ensure_ascii=False,indent=2)
    atomic_write_text(home()/"lumi-pc-report.json",text)
    print(text)
    return 0 if report["tests_passed"] and report["live_benchmark"] is not None else 2


if __name__=="__main__":
    raise SystemExit(main())

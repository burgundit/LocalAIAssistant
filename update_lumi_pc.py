"""Safe native-PC update/registration and local verification of the Lumi checkout."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parent
ALLOWED={
    "https://github.com/burgundit/localaiassistant",
    "https://github.com/burgundit/localaiassistant.git",
    "git@github.com:burgundit/localaiassistant.git",
    "ssh://git@github.com/burgundit/localaiassistant.git",
}


def git(root,*args):
    return subprocess.run(["git","-C",str(root),*args],check=True,capture_output=True,
                          text=True,encoding="utf-8",timeout=120).stdout.strip()


def verify_checkout(root:Path, expected:str, *, update=False):
    if not re.fullmatch(r"[0-9a-f]{40}",expected):
        raise ValueError("Pin the reviewed 40-character GitHub commit SHA")
    remote=git(root,"remote","get-url","origin").lower()
    if remote not in ALLOWED:
        raise ValueError("origin is not the expected public Lumi repository")
    if git(root,"branch","--show-current")!="main":
        raise ValueError("Use a clean existing main checkout; no branch switch will be made")
    if git(root,"-c","core.fsmonitor=false","status","--porcelain","--untracked-files=normal"):
        raise ValueError("Checkout is not clean; preserve or commit local work first")
    if update:
        git(root,"fetch","--no-tags","origin","refs/heads/main")
        if git(root,"rev-parse","FETCH_HEAD")!=expected:
            raise ValueError("Remote main differs from reviewed commit; no merge performed")
        git(root,"merge","--ff-only","FETCH_HEAD")
    if git(root,"rev-parse","HEAD")!=expected:
        raise ValueError("Checkout HEAD differs from reviewed commit")
    return {"verified":True,"commit":expected}


def execute(root:Path,expected:str,*,update=False,install_dependencies=False,model=None):
    report=verify_checkout(root,expected,update=update)
    def run(*args):
        return subprocess.run([sys.executable,*args],cwd=root,check=False).returncode
    if install_dependencies:
        report["dependencies_exit"]=run("-m","pip","install","-r","requirements.txt")
        if report["dependencies_exit"]!=0:return report
    report["regression_exit"]=run("-m","unittest","discover","-q")
    if report["regression_exit"]!=0:return report
    report["registration_exit"]=run("setup_global.py")
    if report["registration_exit"]!=0:return report
    report["init_exit"]=run("lumi_runtime.py","init")
    if report["init_exit"]!=0:return report
    args=["verify_lumi_pc.py"]
    if model:args.extend(["--model",model])
    report["verification_exit"]=run(*args)
    report["dashboard_exit"]=run("lumi_runtime.py","dashboard")
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--expected-commit",required=True)
    p.add_argument("--update",action="store_true")
    p.add_argument("--install-dependencies",action="store_true")
    p.add_argument("--model")
    a=p.parse_args()
    try:
        result=execute(ROOT,a.expected_commit,update=a.update,
                       install_dependencies=a.install_dependencies,model=a.model)
    except (ValueError,OSError,subprocess.SubprocessError):
        p.exit(2,"PC update stopped: verify clean main, expected public origin, and pinned GitHub SHA. No forced update.\n")
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result.get("verification_exit")==0 and result.get("dashboard_exit")==0 else 2


if __name__=="__main__":
    raise SystemExit(main())

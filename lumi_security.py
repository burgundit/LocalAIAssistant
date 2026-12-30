"""Read-only local changed-file secret scan. No source or secret is printed."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import local_assistant as la
import lumi_projects as projects
import lumi_scope as scope

MAX_FILE=1_000_000
MAX_TOTAL=8_000_000
MAX_FILES=1000


def scan(root: Path, base="HEAD", *, require_gitleaks=False):
    root=root.expanduser().resolve()
    changed=projects.changed_paths(root,base)
    tracked=scope.git_paths(root)
    if tracked is None:
        raise ValueError("Git worktree required")
    paths=sorted(changed & tracked)
    flagged=[]; skipped=0; checked=0; deleted=0; total=0; payload=[]
    for name in paths:
        p=root/name
        if not p.exists():
            deleted+=1
            continue
        resolved=p.resolve()
        if (not resolved.is_relative_to(root) or resolved!=p.absolute() or p.is_symlink()
                or not p.is_file()):
            skipped+=1
            continue
        if not scope.safe_relative(name) or not la.is_text_file(p) and p.name.startswith(".env"):
            flagged.append(name)
            continue
        if not la.is_text_file(p):
            skipped+=1
            continue
        if checked>=MAX_FILES:
            skipped+=1
            continue
        content=la.read_text(p,MAX_FILE)
        if content is None:
            skipped+=1
            continue
        raw=content.encode()
        if total+len(raw)>MAX_TOTAL:
            skipped+=1
            continue
        checked+=1;total+=len(raw)
        if scope.contains_secret(content):
            flagged.append(name)
        payload.append(raw)
    exe=shutil.which("gitleaks")
    if exe and Path(exe).resolve().is_relative_to(root):
        exe=None
    engine="unavailable"
    external_flag=False
    if exe and payload:
        # Current Gitleaks stdin mode, default built-in rules; do not trust a
        # repo config or print the scanner's findings (even redacted).
        env={k:v for k,v in os.environ.items() if not k.upper().startswith("GITLEAKS_CONFIG")}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                proc=subprocess.run([str(Path(exe).resolve()),"stdin","--no-banner",
                                     "--redact=100","--exit-code","17","--log-level","error"],
                                    input=b"\n\n".join(payload),capture_output=True,
                                    cwd=tmp,env=env,timeout=60)
            engine="ok" if proc.returncode in {0,17} else "error"
            external_flag=proc.returncode==17
        except (OSError,subprocess.SubprocessError):
            engine="error"
    elif exe and not payload:
        engine="nothing_to_scan"
    finding=bool(flagged or external_flag)
    complete=not skipped and engine in {"ok","nothing_to_scan"}
    status="findings" if finding else ("passed" if complete else ("incomplete" if require_gitleaks or skipped or engine=="error" else "builtin_only"))
    return {"status":status,"checked_text_files":checked,"skipped_files":skipped,
            "deleted_files":deleted,"builtin_flagged_files":len(flagged),
            "flagged_paths":flagged,"external_findings":external_flag,
            "gitleaks":engine,"complete":complete and not finding,
            "note":"Local bounded changed-file scan; no history, binary or guaranteed secret detection."}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--path",default=Path("."),type=Path)
    p.add_argument("--base",default="HEAD")
    p.add_argument("--require-gitleaks",action="store_true")
    a=p.parse_args()
    try:
        result=scan(a.path,a.base,require_gitleaks=a.require_gitleaks)
    except (OSError,ValueError,subprocess.SubprocessError) as e:
        p.exit(2,f"{e}\n")
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 1 if result["status"]=="findings" else (0 if result["status"]=="passed" else 2)


if __name__=="__main__":
    raise SystemExit(main())

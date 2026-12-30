"""Conservative local-only test selection; release or uncertainty means full tests."""
from __future__ import annotations

from pathlib import Path
import lumi_index
import lumi_projects as projects


def plan(root: Path, entry: dict, base: str, *, release=False):
    kind = entry.get("profile")
    changed = projects.changed_paths(root,base)
    files = entry.get("node_tests",[]) if kind=="web-game" else []
    def full(reason):
        return {"mode":"full","reason":reason,"changed_count":len(changed),"tests":files}
    if release:
        return full("release gate")
    if not changed:
        return {"mode":"skip","reason":"no changes","changed_count":0,"tests":[]}
    if all(Path(p).suffix.lower() in {".md",".rst"} for p in changed):
        return {"mode":"skip","reason":"documentation only","changed_count":len(changed),"tests":[]}
    if kind!="web-game" or not isinstance(files,list) or not files:
        return full("profile requires full configured validation")
    if len(files)>30 or any(not isinstance(p,str) for p in files):
        raise ValueError("Configure trusted test paths")
    index = lumi_index.project_index(root,"web-game")
    items = index["files"]
    inventory=set(items)
    if index["skipped"] or not changed <= inventory or not set(files)<=inventory:
        return full("missing, renamed, unsupported or excluded input")
    if any(Path(p).suffix.lower() not in lumi_index.JS for p in changed):
        return full("non-JS or shared configuration change")
    # Construct reachable closures for every configured test. An uncertain local
    # import, package alias, or dynamic loader makes the whole plan full.
    closures={}
    for test in files:
        seen=set(); pending=[test]
        while pending:
            p=pending.pop()
            if p in seen: continue
            seen.add(p)
            item=items[p]
            if not item["complete"]:
                return full("dependency discovery incomplete")
            for spec in item["imports"]:
                if spec.startswith(("./","../")):
                    dep=lumi_index.resolve_js(p,spec,inventory)
                    if not dep:
                        return full("relative import unresolved")
                    pending.append(dep)
                elif not spec.startswith("node:"):
                    return full("external or alias dependency; cannot prove scope")
        closures[test]=seen
    if not all(any(p in deps for deps in closures.values()) for p in changed):
        return full("changed source has no confirmed test edge")
    selected=[test for test in files if changed & closures[test]]
    if not selected or len(selected)==len(files):
        return full("all configured tests affected")
    return {"mode":"selected","reason":"known static test dependency graph (advisory); full before release",
            "changed_count":len(changed),"tests":selected}

"""Content-addressed private symbol/dependency index for local project navigation.

Python uses its standard AST. JS/TS and C#/GDScript records are conservative
lexical hints, not a complete language parser or proof of test coverage.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sqlite3
import time
from pathlib import Path, PurePosixPath
import posixpath

import local_assistant as la
import lumi_scope as scope
from lumi_queue import home

VERSION = 2
JS = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}
LANGUAGES = JS | {".py", ".cs", ".gd"}
MAX_INDEX_FILES = 20_000
DECLARATION = re.compile(
    r"^\s*(?:(?:export|default|public|private|internal|protected|static|async|abstract|sealed|partial)\s+)*"
    r"(?:class|interface|enum|struct|function|func|const|let|var)\s+([A-Za-z_$][\w$]*)",
    re.MULTILINE,
)
CS_METHOD = re.compile(
    r"^\s*(?:(?:public|private|internal|protected|static|async|virtual|override|sealed|new|partial)\s+)+"
    r"[\w<>,.\[\]?]+\s+([A-Za-z_]\w*)\s*\(", re.MULTILINE,
)
JS_IMPORT = re.compile(
    r"""(?:\b(?:import|export)\s+[^;\n]*?\bfrom\s*|\bimport\s*|\b(?:import|require)\s*\(\s*)['"]([^'"\n]+)['"]""",
    re.MULTILINE,
)
DYNAMIC = re.compile(r"""\b(?:require|import)\s*\(\s*(?!['"])[^\s'"]""")
# Recognize common static relative imports, but mark all dynamic or alias-based
# dependencies uncertain for selective testing.


def parse(relative: str, text: str) -> dict:
    ext = Path(relative).suffix.lower()
    symbols, imports = [], []
    complete = False
    if ext == ".py":
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            tree = None
        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    symbols.append((node.name, node.lineno))
                elif isinstance(node, ast.Import):
                    imports.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    prefix="."*node.level+(node.module or "")
                    if node.module:
                        imports.append(prefix)
                    for alias in node.names:
                        if alias.name!="*":
                            imports.append(prefix+("." if node.module else "")+alias.name)
    elif ext in LANGUAGES:
        for pattern in (DECLARATION, CS_METHOD) if ext == ".cs" else (DECLARATION,):
            for match in pattern.finditer(text):
                symbols.append((match.group(1), text.count("\n", 0, match.start(1)) + 1))
        if ext==".gd":
            imports=re.findall(r"""\b(?:load|preload)\s*\(\s*['"]res://([^'"\n]+)['"]""",text)
        elif ext==".cs":
            imports=re.findall(r"(?m)^\s*using\s+([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*;",text)
        if ext in JS:
            imports = [m.group(1) for m in JS_IMPORT.finditer(text)]
            # Any require/import calls not fully handled get a conservative full-test fallback.
            literal_calls = len(re.findall(r"""\b(?:require|import)\s*\(\s*['"][^'"\n]+['"]\s*\)""", text))
            calls = len(re.findall(r"\b(?:require|import)\s*\(", text))
            declarations = len(re.findall(r"(?m)^\s*(?:import\s+(?!\()|export\s+[^;\n]*\bfrom\s+)", text))
            complete = (not DYNAMIC.search(text) and calls == literal_calls
                        and declarations <= len(imports)
                        and not re.search(r"\b(?:eval|new\s+Function|import\.meta\.glob|readFile(?:Sync)?|createRequire|require\.resolve|Worker)\s*\(", text))
    return {"symbols": sorted(set(symbols), key=lambda x: (x[1], x[0]))[:500],
            "imports": sorted(set(imports))[:500], "complete": complete and len(set(imports)) <= 500}


def resolve_js(path: str, spec: str, inventory: set[str]) -> str | None:
    if not spec.startswith(("./", "../")):
        return None
    target = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
    if target == ".." or target.startswith("../"):
        return None
    choices = [target] + [target + ext for ext in (".mjs", ".js", ".cjs", ".ts", ".tsx", ".jsx")]
    choices += [target + "/index" + ext for ext in (".mjs", ".js", ".cjs", ".ts", ".tsx", ".jsx")]
    return next((p for p in choices if p in inventory), None)


def resolve_dependency(path,spec,inventory):
    ext=Path(path).suffix.lower()
    if ext in JS:
        return resolve_js(path,spec,inventory)
    if ext==".gd":
        return spec if spec in inventory else None
    if ext!=".py":
        return None  # C# namespaces alone do not establish file-level dependencies
    count=len(spec)-len(spec.lstrip("."))
    module=spec.lstrip(".").replace(".","/")
    if count:
        base=posixpath.dirname(path)
        for _ in range(count-1):
            base=posixpath.dirname(base)
        targets=[posixpath.normpath(posixpath.join(base,module))]
    else:
        targets=[module,"src/"+module]
    for target in targets:
        if target.startswith("../"):continue
        for candidate in (target+".py",target.rstrip("/")+"/__init__.py"):
            if candidate in inventory:return candidate
    return None


def project_index(root: Path, profile_name="auto", *, cached=True):
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise ValueError("Project directory does not exist")
    profile_name, _, excludes, paths = scope.scan_scope(
        root, profile_name, configured=la.load_config(root).get("profile"),
        base_dirs=la.IGNORED_DIRS,
    )
    directory = home() / "symbol-index"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    namespace = hashlib.sha256(str(root).encode()).hexdigest()
    db = sqlite3.connect(directory / (namespace + ".sqlite") if cached else ":memory:", timeout=10)
    result, hits, misses, skipped = {}, 0, 0, 0
    try:
        db.execute("CREATE TABLE IF NOT EXISTS index_v1(path TEXT PRIMARY KEY,digest TEXT NOT NULL,data TEXT NOT NULL,seen REAL NOT NULL)")
        entries = sorted(la.iter_scan_paths(root, only_paths=paths, ignored_dirs=excludes),
                         key=lambda x: x[1])
        for path, relative in entries:
            if path.suffix.lower() not in LANGUAGES:
                continue
            if hits + misses + skipped >= MAX_INDEX_FILES:
                skipped += 1
                continue
            text = la.read_text(path, la.DEFAULTS["max_file_bytes"])
            if text is None or scope.contains_secret(text):
                skipped += 1
                continue
            digest = hashlib.sha256((str(VERSION)+"\0"+text).encode()).hexdigest()
            row = db.execute("SELECT data FROM index_v1 WHERE path=? AND digest=?", (relative,digest)).fetchone()
            if row:
                item = json.loads(row[0]); hits += 1
            else:
                item = parse(relative,text); misses += 1
            result[relative] = item
            db.execute("INSERT OR REPLACE INTO index_v1 VALUES(?,?,?,?)",
                       (relative,digest,json.dumps(item,ensure_ascii=False),time.time()))
        # Delete stale/now excluded paths rather than serving obsolete metadata.
        for (path,) in db.execute("SELECT path FROM index_v1").fetchall():
            if path not in result:
                db.execute("DELETE FROM index_v1 WHERE path=?", (path,))
        db.commit()
    finally:
        db.close()
    return {"profile":profile_name,"files":result,"cache_hits":hits,"cache_misses":misses,
            "skipped":skipped,"indexed":len(result)}


def lookup(root: Path, term: str, limit=30, profile_name="auto"):
    if not isinstance(term,str) or not re.fullmatch(r"[\w$.-]{2,96}",term) or scope.contains_secret(term):
        raise ValueError("Use a literal symbol identifier")
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("Invalid limit")
    index = project_index(root,profile_name)
    inventory = set(index["files"])
    hits=[]
    for path,item in index["files"].items():
        for symbol,line in item["symbols"]:
            if symbol.casefold()==term.casefold():
                deps=[resolved for spec in item["imports"]
                      if (resolved:=resolve_dependency(path,spec,inventory))]
                hits.append({"file":path,"line":line,"symbol":symbol,"local_dependencies":deps[:15]})
    return {"profile":index["profile"],"hits":hits[:limit],"limit_reached":len(hits)>limit,
            **{k:index[k] for k in ("cache_hits","cache_misses","indexed","skipped")},
            "basis":"local AST/lexical metadata; verify source"}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--path",type=Path,default=Path("."))
    p.add_argument("--term",required=True)
    p.add_argument("--profile",default="auto")
    p.add_argument("--limit",type=int,default=30)
    a=p.parse_args()
    try:
        print(json.dumps(lookup(a.path,a.term,a.limit,a.profile),ensure_ascii=False,indent=2))
    except (ValueError,OSError,sqlite3.Error) as e:
        p.exit(2,f"{e}\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())

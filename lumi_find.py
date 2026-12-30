"""Locate exact identifiers with ripgrep, returning safe path/line references only.

ripgrep is optional, executed locally with explicit arguments and no config.
When absent or unsuccessful, use the equivalent Python literal search.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import local_assistant as la
import lumi_scope as scope


def eligible(root: Path, profile_name: str) -> tuple[str, list[tuple[Path, str]]]:
    cfg = la.load_config(root)
    name, _, excludes, only = scope.scan_scope(
        root, profile_name, configured=cfg.get("profile"),
        base_dirs=la.IGNORED_DIRS,
    )
    return name, sorted(la.iter_scan_paths(root, only_paths=only, ignored_dirs=excludes),
                        key=lambda item: item[1].casefold())


def batches(paths):
    batch = []
    length = 0
    for path in paths:
        size = len(str(path)) + 3
        if batch and (length + size > 16_000 or len(batch) >= 128):
            yield batch
            batch, length = [], 0
        batch.append(path)
        length += size
    if batch:
        yield batch


def rg_matches(executable, root, term, paths, max_bytes):
    """Return matching file names only; never return rg stdout to the agent."""
    result = subprocess.run(
        [executable, "--no-config", "--no-ignore", "--hidden", "--fixed-strings",
         "--case-sensitive", "--files-with-matches", "--null",
         "--max-filesize", str(max_bytes), "-e", term, "--", *map(str, paths)],
        cwd=root, capture_output=True, timeout=15, check=False,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError("ripgrep lookup failed")
    return {os.path.normcase(os.path.normpath(os.fsdecode(p)))
            for p in result.stdout.split(b"\0") if p}


def find(root: Path, term: str, *, profile_name: str = "auto", limit: int = 25,
         use_rg: bool = True) -> dict:
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise ValueError("Project directory does not exist")
    if (not isinstance(term, str) or not re.fullmatch(r"[\w.$:-]{2,96}", term)
            or scope.contains_secret(term)):
        raise ValueError("Enter a short literal function, class or identifier name")
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("limit must be 1–50")
    name, files = eligible(root, profile_name)
    max_bytes = min(la.DEFAULTS["max_file_bytes"], 300_000)
    # Prefer the installed OSS executable, not an arbitrary executable in a repo.
    executable = shutil.which("rg") if use_rg else None
    if executable:
        executable = str(Path(executable).resolve())
        if Path(executable).is_relative_to(root):
            executable = None
    if executable:
        try:
            matching = set()
            for group in batches([path for path, _ in files]):
                matching.update(rg_matches(executable, root, term, group, max_bytes))
            files = [(p, r) for p, r in files
                     if os.path.normcase(os.path.normpath(str(p))) in matching]
            backend = "ripgrep"
        except (OSError, RuntimeError, subprocess.SubprocessError):
            backend = "python"
    else:
        backend = "python"
    results = []
    verified = 0
    for path, relative in files:
        if path.is_symlink() or not path.is_file():
            continue
        text = la.read_text(path, max_bytes)
        if text is None or scope.contains_secret(text):
            continue
        verified += 1
        for number, line in enumerate(text.splitlines(), 1):
            if term in line:
                results.append({"file": relative, "line": number})
                if len(results) == limit:
                    return {"backend": backend, "profile": name, "hits": results,
                            "limit_reached": True, "files_content_checked": verified}
    return {"backend": backend, "profile": name, "hits": results,
            "limit_reached": False, "files_content_checked": verified}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--path", default=Path("."), type=Path)
    p.add_argument("--term", required=True)
    p.add_argument("--profile", default="auto")
    p.add_argument("--limit", type=int, default=25)
    p.add_argument("--no-rg", action="store_true")
    a = p.parse_args()
    try:
        result = find(a.path, a.term, profile_name=a.profile, limit=a.limit, use_rg=not a.no_rg)
    except (OSError, ValueError) as error:
        p.exit(2, f"{error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Local scan scope: Git ignore rules, safe profiles and conservative secret screening.

Only public source metadata is inferred; no network access or third-party service.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

PROFILES = {
    "default": {"include_dirs": [], "exclude_dirs": [], "max_files": 5},
    "web-game": {"include_dirs": ["dist"], "exclude_dirs": ["captures", "screenshots"], "max_files": 8},
    "unity": {"include_dirs": [], "exclude_dirs": ["temp", "obj", "builds", "logs", "usersettings"], "max_files": 6},
    "canon": {"include_dirs": [], "exclude_dirs": ["art", "media"], "max_files": 8},
}

PRIVATE_DIRS = frozenset({
    ".git", ".ssh", ".aws", ".azure", ".gnupg", ".kube", ".local-ai",
    ".lumi", "secrets", "credentials", "private", "testresults",
})
PRIVATE_NAMES = frozenset({
    ".localassistant.json", ".npmrc", ".pypirc", ".netrc", "_netrc",
    "portfolio.json", "token.json", "tokens.json", "auth.json",
    "credentials.json", "secrets.json", "settings.local.json",
})
# Conservative high-confidence patterns only; developer must still review any output.
SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bsk-(?:proj-|ant-api\d+-)?[A-Za-z0-9_-]{24,}\b"),
)


def profile(name: str) -> dict:
    if not isinstance(name, str) or name not in PROFILES:
        raise ValueError("Unknown profile")
    return PROFILES[name]


def git_paths(root: Path) -> set[str] | None:
    """Return tracked + non-ignored untracked files; never widen a subfolder.

    In an explicitly supplied non-Git directory preserve ordinary local scan
    behavior. If a detected Git root cannot be enumerated, fail closed.
    """
    # Use Git's ignore rules from nested paths too, without expanding scope.
    marker = next((p / ".git" for p in (root, *root.parents)
                   if (p / ".git").exists() or (p / ".git").is_symlink()), None)
    if marker is None:
        return None
    try:
        run = subprocess.run(
            ["git", "-C", str(root), "-c", "core.fsmonitor=false",
             "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            check=True, capture_output=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("Unable to enumerate Git worktree safely") from error
    return {os.fsdecode(item).replace(os.sep, "/") for item in run.stdout.split(b"\0") if item}


def resolve_profile(root: Path, requested: str = "auto", *, configured: str | None = None,
                    paths: set[str] | None = None) -> str:
    """Detect source-bearing web dist, Unity, and canon layouts conservatively."""
    if requested != "auto":
        profile(requested)
        return requested
    if configured is not None:
        profile(configured)
        return configured
    if (root / "ProjectSettings" / "ProjectVersion.txt").is_file() and (root / "Assets").is_dir():
        return "unity"
    if (root / "scripts" / "validate_canon.py").is_file() and (root / "data" / "source").is_dir():
        return "canon"
    # Do not admit generated dist merely because it exists in an arbitrary repo.
    # A tracked module with root-level tests is evidence of source-bearing dist.
    if paths is not None:
        if (any(p.startswith("dist/") and p.endswith(".mjs") for p in paths)
                and any("/" not in p and p.endswith(".test.mjs") for p in paths)):
            return "web-game"
    if (root / "dist" / "app.mjs").is_file() and (root / "dist" / "game.mjs").is_file() and (root / "game.test.mjs").is_file():
        return "web-game"
    return "default"


def safe_relative(relative: str) -> bool:
    parts = relative.lower().split("/")
    if not parts or any(part in PRIVATE_DIRS for part in parts[:-1]):
        return False
    name = parts[-1]
    return not (name in PRIVATE_NAMES or name.startswith(".env")
                or name.endswith((".pem", ".key", ".pfx", ".p12", ".kdbx"))
                or re.fullmatch(r"(?:credentials|secrets|tokens?)[._-].+\.(?:json|ya?ml|toml|ini|txt)", name))


def contains_secret(text: str) -> bool:
    return any(pattern.search(text) for pattern in SECRET_PATTERNS)


def scan_scope(root: Path, requested: str = "auto", *, configured: str | None = None,
               base_dirs: set[str], only_paths: set[str] | None = None):
    paths = git_paths(root)
    name = resolve_profile(root, requested, configured=configured, paths=paths)
    p = profile(name)
    excluded = (base_dirs - set(p["include_dirs"])) | set(p["exclude_dirs"]) | PRIVATE_DIRS
    if paths is not None:
        only_paths = paths if only_paths is None else (paths & only_paths)
    return name, p, excluded, only_paths

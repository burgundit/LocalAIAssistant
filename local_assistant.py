#!/usr/bin/env python3
"""Create a compact, local-model-generated context pack for coding agents."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import lumi_scope


TEXT_EXTENSIONS = {
    ".cs", ".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".java", ".kt", ".swift",
    ".go", ".rs", ".cpp", ".cc", ".c", ".h", ".hpp", ".rb", ".php",
    ".ps1", ".sh", ".sql", ".html", ".css", ".scss", ".json", ".toml",
    ".yaml", ".yml", ".xml", ".md", ".txt", ".ini", ".cfg", ".gradle",
}
SPECIAL_FILENAMES = {"dockerfile", "makefile", "gemfile", "procfile"}
SENSITIVE_FILENAMES = {
    ".env", ".env.local", ".env.development", ".env.production", "credentials",
    "credentials.json", "secrets.json", "settings.local.json", "id_rsa", "id_ed25519",
}
IGNORED_DIRS = {
    ".git", ".idea", ".vs", ".vscode", ".local-ai", ".lumi", "node_modules", "vendor",
    "dist", "build", "bin", "obj", "target", "coverage", "library", "logs",
    "temp", "tmp", "packages", "__pycache__", ".pytest_cache", ".venv", "venv",
}
STOP_WORDS = {
    "the", "and", "for", "with", "from", "this", "that", "into", "find", "please",
    "관련", "파일", "파일을", "코드", "찾아", "요약", "요약해줘", "분석", "해줘", "대한", "어떻게", "있는",
}
KOREAN_ENDINGS = (
    "하는지", "되는지", "했는지", "됐는지", "에서", "에게", "으로", "하는", "되는", "하고", "해서",
    "을", "를", "은", "는", "이", "가", "에", "의", "로", "와", "과",
)
EXCERPT_LINES_BEFORE = 8
EXCERPT_LINES_AFTER = 16
PREVIEW_CHARS = 1_800
DEFAULTS = {
    "model": "qwen2.5-coder:7b",
    "output": ".local-ai/context-pack.md",
    "max_files": 5,
    "max_chars": 80_000,
    "max_chars_per_file": 20_000,
    "max_file_bytes": 300_000,
}
MAX_CONTEXT = 32_768  # Context limit of the recommended qwen2.5-coder models.
PACK_OUTPUT_TOKENS = 700
TOKEN_MARGIN = 1.3  # estimate_tokens is rough; leave room for undercounting.

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


@dataclass
class Candidate:
    path: Path
    relative: str
    text: str
    score: int
    source: str = ""  # Full file text; excerpts are cut from it.


def estimate_tokens(text: str) -> int:
    """Estimate tokens cheaply; this is for before/after comparison, not billing."""
    ascii_count = sum(1 for char in text if ord(char) < 128)
    non_ascii_count = len(text) - ascii_count
    return max(1, round(ascii_count / 4 + non_ascii_count / 1.5))


def strip_particle(term: str) -> str:
    """Drop a Korean ending so that '도발에' also finds '도발'."""
    for ending in KOREAN_ENDINGS:
        if term.endswith(ending) and len(term) - len(ending) >= 2:
            return term[: -len(ending)]
    return term


def query_terms(question: str) -> list[str]:
    """Turn a natural-language question into searchable words and remove filler words."""
    terms = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}|[가-힣]{2,}", question.lower())
    stems = (strip_particle(term) for term in terms if term not in STOP_WORDS)
    return list(dict.fromkeys(stem for stem in stems if stem not in STOP_WORDS))


def is_text_file(path: Path) -> bool:
    """Allow source-like text while keeping credentials, keys, and local secrets out."""
    name = path.name.lower()
    if (name in SENSITIVE_FILENAMES or name.startswith(".env.")
            or name.endswith((".pem", ".key", ".pfx", ".p12"))):
        return False
    return path.suffix.lower() in TEXT_EXTENSIONS or name in SPECIAL_FILENAMES


def read_text(path: Path, max_file_bytes: int) -> str | None:
    try:
        if path.stat().st_size > max_file_bytes:
            return None
        raw = path.read_bytes()
        if b"\x00" in raw:
            return None
        return raw.decode("utf-8", errors="replace")
    except (OSError, UnicodeError):
        return None


def score_file(relative: str, text: str, terms: list[str]) -> int:
    """Rank filename/path matches above ordinary content matches."""
    if not terms:
        return 1
    path_lower = relative.lower()
    sample = text[:120_000].lower()
    score = 0
    for term in terms:
        if term in Path(relative).name.lower():
            score += 18
        elif term in path_lower:
            score += 9
        occurrences = sample.count(term)
        score += min(occurrences, 12) * 2
    if score and Path(relative).name.lower() in {"readme.md", "agents.md", "package.json", "pyproject.toml"}:
        score += 2
    return score


def excerpt(text: str, terms: list[str], budget: int) -> str:
    """Keep the parts of a long file that match the question, with line numbers.

    Terms that are rare in the file count more, so one line about the question
    beats many lines that only repeat the class name.
    """
    if len(text) <= budget:
        return text
    lines = text.splitlines()
    lowered = [line.lower() for line in lines]
    hits = {term: [i for i, line in enumerate(lowered) if term in line] for term in terms}
    weights = {term: len(found) ** -0.5 for term, found in hits.items() if found}
    line_terms: dict[int, set[str]] = {}
    for term in weights:
        for index in hits[term]:
            line_terms.setdefault(index, set()).add(term)

    def window(index: int) -> range:
        return range(max(0, index - EXCERPT_LINES_BEFORE), min(len(lines), index + EXCERPT_LINES_AFTER + 1))

    def value(index: int) -> tuple[float, float]:
        nearby = set().union(*(line_terms.get(i, set()) for i in window(index)))
        return sum(weights[t] for t in nearby), sum(weights[t] for t in line_terms[index])

    chosen: set[int] = set()
    used = 0
    for index in sorted(line_terms, key=lambda i: (*(-v for v in value(i)), i)):
        if index in chosen:
            continue
        added = [i for i in window(index) if i not in chosen]
        size = sum(len(lines[i]) + 1 for i in added) + 30  # 30: line-number marker
        if used + size <= budget:
            chosen.update(added)
            used += size
    if not chosen:
        return text[:budget]

    parts: list[str] = []
    ordered = sorted(chosen)
    start = 0
    for position in range(1, len(ordered) + 1):
        if position == len(ordered) or ordered[position] != ordered[position - 1] + 1:
            block = ordered[start:position]
            parts.append(f"[lines {block[0] + 1}-{block[-1] + 1}]\n" + "\n".join(lines[i] for i in block))
            start = position
    return "\n".join(parts)


def candidate_category(item: Candidate) -> str:
    relative = item.relative.lower()
    name = item.path.name.lower()
    if "test" in name or any(part in {"test", "tests", "spec", "specs"} for part in Path(relative).parts):
        return "tests"
    if item.path.suffix.lower() in {
        ".cs", ".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".java", ".kt", ".swift",
        ".go", ".rs", ".cpp", ".cc", ".c", ".h", ".hpp", ".rb", ".php", ".sql",
    }:
        return "code"
    if item.path.suffix.lower() == ".md":
        return "docs"
    return "config"


def iter_scan_paths(root: Path, *, only_paths=None, ignored_dirs=None):
    """Enumerate safe source paths without reading their contents."""
    exclusions = (IGNORED_DIRS if ignored_dirs is None else ignored_dirs) | lumi_scope.PRIVATE_DIRS
    allowed_dirs = None
    if only_paths is not None:
        allowed_dirs = {parent.as_posix() for relative in only_paths
                        for parent in Path(relative).parents}
    for current_root, dirs, files in os.walk(root):
        base = Path(current_root)
        dirs[:] = [directory for directory in dirs
                   if directory.lower() not in exclusions
                   and (allowed_dirs is None or (base / directory).relative_to(root).as_posix() in allowed_dirs)
                   and not (base / directory).is_symlink()
                   and not getattr(base / directory, "is_junction", lambda: False)()]
        for filename in files:
            path = base / filename
            if path.is_symlink() or not path.is_file() or not is_text_file(path):
                continue
            relative = path.relative_to(root).as_posix()
            if (only_paths is not None and relative not in only_paths) or not lumi_scope.safe_relative(relative):
                continue
            yield path, relative


def select_candidates(
    root: Path,
    question: str,
    max_files: int,
    max_chars: int,
    max_chars_per_file: int,
    max_file_bytes: int,
    *, only_paths=None, ignored_dirs=None, score_cache=None,
) -> tuple[list[Candidate], int, int]:
    """Scan once, rank matches, then reserve room for code, tests, docs, and config.

    The per-file limit prevents one large README or design document from consuming
    the entire prompt budget before implementation files can be included.
    """
    terms = query_terms(question)
    candidates: list[Candidate] = []
    scanned_tokens = 0
    scanned_files = 0

    for path, relative in iter_scan_paths(root, only_paths=only_paths, ignored_dirs=ignored_dirs):
        text = read_text(path, max_file_bytes)
        if text is None or lumi_scope.contains_secret(text):
            continue
        scanned_files += 1
        score, count = (score_cache.score(relative, text, terms) if score_cache is not None
                        else (score_file(relative, text, terms), estimate_tokens(text)))
        scanned_tokens += count
        if score > 0:
            candidates.append(Candidate(path, relative, text, score))

    candidates.sort(key=lambda item: (-item.score, len(item.relative), item.relative.lower()))
    # Seed each category with its best match so a useful answer has both context
    # and implementation evidence when the repository contains those categories.
    diversified: list[Candidate] = []
    for category in ("code", "tests", "docs", "config"):
        first = next((item for item in candidates if candidate_category(item) == category), None)
        if first is not None:
            diversified.append(first)
    diversified.extend(item for item in candidates if item not in diversified)
    selected: list[Candidate] = []
    used_chars = 0
    # Reserve a slice for each requested file. Without this, the first large
    # match can use the whole budget and hide the docs/tests the user asked for.
    fair_share = max(1_000, max_chars // max_files)
    per_file_budget = min(max_chars_per_file, fair_share)
    for item in diversified:
        if len(selected) >= max_files:
            break
        remaining = max_chars - used_chars
        if remaining <= 0:
            break
        text = excerpt(item.text, terms, min(remaining, per_file_budget))
        if not text:
            continue
        selected.append(Candidate(item.path, item.relative, text, item.score, item.text))
        used_chars += len(text)
    return selected, scanned_files, scanned_tokens


class LocalNoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def local_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), LocalNoRedirect())


def ollama_request(endpoint: str, payload: dict, timeout: int = 600) -> dict:
    """Call Ollama's local HTTP API; no cloud API key or external upload is used."""
    if "cloud" in str(payload.get("model", "")).lower():
        raise ValueError("Lumi local execution does not allow cloud model tags")
    request = urllib.request.Request(
        f"http://127.0.0.1:11434{endpoint}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with local_opener().open(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def ollama_tags(timeout: int = 5) -> dict:
    with local_opener().open("http://127.0.0.1:11434/api/tags", timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def context_size(prompt: str, output_tokens: int) -> int:
    """Request enough context: Ollama's default (often 4096) silently cuts the prompt."""
    needed = round(estimate_tokens(prompt) * TOKEN_MARGIN) + output_tokens
    return min(MAX_CONTEXT, max(4096, -(-needed // 4096) * 4096))


def fit_candidates(selected: list[Candidate], token_budget: int, terms: list[str]) -> list[Candidate]:
    """Shorten excerpts evenly when they exceed what the model can read."""
    total = estimate_tokens(build_source_context(selected))
    if total <= token_budget:
        return selected
    # Korean uses more tokens per character, so shrink until the estimate fits.
    ratio = token_budget / total
    while True:
        fitted = [
            Candidate(item.path, item.relative,
                      excerpt(item.source or item.text, terms, int(len(item.text) * ratio)),
                      item.score, item.source)
            for item in selected
        ]
        if ratio < 0.01 or estimate_tokens(build_source_context(fitted)) <= token_budget:
            return fitted
        ratio *= 0.9


def build_source_context(selected: list[Candidate]) -> str:
    chunks = []
    for item in selected:
        chunks.append(f"\n--- FILE: {item.relative} | relevance={item.score} ---\n{item.text}")
    return "".join(chunks)


def deterministic_pack(question: str, selected: list[Candidate]) -> str:
    """Create a no-model fallback so file discovery still works offline."""
    lines = [
        "# Lumi Context Pack (루미 컨텍스트 팩)",
        "",
        "## Task",
        "",
        question,
        "",
        "## Selected files",
        "",
    ]
    terms = query_terms(question)
    for item in selected:
        preview = excerpt(item.source or item.text, terms, PREVIEW_CHARS)
        lines.extend([
            f"### `{item.relative}` (relevance {item.score})",
            "",
            "```text",
            preview,
            "```",
            "",
        ])
    lines.extend([
        "## Handoff instruction",
        "",
        "Verify these excerpts against the repository before editing. Do not assume omitted files are irrelevant.",
    ])
    return "\n".join(lines)


def model_pack(question: str, selected: list[Candidate], model: str) -> str:
    """Ask the local model for a short, evidence-based handoff summary."""
    readable = int((MAX_CONTEXT - PACK_OUTPUT_TOKENS) / TOKEN_MARGIN)
    fitted = fit_candidates(selected, readable - estimate_tokens(question) - 500, query_terms(question))
    source_context = build_source_context(fitted)
    prompt = f"""You are Lumi, a local repository-reading assistant. You compress repository evidence for a senior coding agent.

Repository excerpts:
{source_context}

User task:
{question}

First repeat the user task exactly in the '작업 요약' section. Produce a compact Markdown context pack in Korean. Preserve exact file paths, symbol names, configuration keys, error messages, and important values. Include only evidence supported by the excerpts. If the excerpts do not answer the task, say '제공된 발췌에서 확인하지 못함' instead of guessing. Never invent a filename, class, error, or execution step. Use these sections:
1. 작업 요약
2. 관련 파일과 역할
3. 확인된 실행 흐름 또는 데이터 흐름
4. 위험과 불확실성
5. Codex/Claude가 확인하거나 실행할 항목

Never claim that you ran tests or commands. Never instruct the agent to trust the summary without checking source files. Do not reproduce long source blocks."""
    result = ollama_request(
        "/api/generate",
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": 0.1,
                "num_predict": PACK_OUTPUT_TOKENS,
                "num_ctx": context_size(prompt, PACK_OUTPUT_TOKENS),
            },
        },
    )
    response = result["response"].strip()
    selected_paths = {item.relative.replace("\\", "/") for item in selected}
    source_text = source_context.replace("\\", "/")
    # A local model can still guess a plausible-looking path. Reject that output
    # and fall back to source excerpts instead of handing invented facts to an agent.
    mentioned_paths = set()
    for value in re.findall(r"`([^`]+)`", response):
        normalized = value.replace("\\", "/")
        if not any(char.isspace() for char in normalized) and ("/" in normalized or Path(normalized).suffix):
            mentioned_paths.add(normalized)
    unknown_paths = sorted(
        path for path in mentioned_paths
        if path not in selected_paths and path not in source_text
    )
    if unknown_paths:
        warning = (
            "\n\n## Local model validation\n\n"
            "모델이 발췌에 없는 경로를 언급해 원문 발췌 모드로 대체했습니다: "
            + ", ".join(f"`{path}`" for path in unknown_paths)
        )
        return deterministic_pack(question, selected) + warning
    return "# Lumi Context Pack (루미 컨텍스트 팩)\n\n" + response


def resolve_output(root: Path, output: str, *, output_dir: Path | None = None) -> Path:
    """Allow only a Markdown pack in Lumi's dedicated output directory.

    A project may supply .localassistant.json. Its output value is not permission
    to write to an arbitrary path. The worker alone supplies its private directory.
    Reject links/reparse paths rather than following them, including the parent.
    """
    root = root.resolve()
    directory = root / ".local-ai" if output_dir is None else Path(output_dir)
    if not directory.is_absolute() or directory.resolve() != directory:
        raise ValueError("Lumi output directory must not use links or traversal")
    path = Path(output).expanduser()
    if not path.is_absolute():
        path = root / path
    name = path.name
    if (path.parent != directory or path.suffix.lower() != ".md"
            or not name or name.startswith(".") or name.rstrip(" .") != name
            or any(c in name for c in ':<>|?*"')
            or path.is_reserved() or path.resolve() != path
            or path.is_symlink() or (path.exists() and not path.is_file())):
        raise ValueError("Output must be a Markdown file directly inside Lumi's output directory")
    return path


def load_config(root: Path) -> dict:
    # Configuration belongs to the target project, so each project can tune its
    # own limits without changing this tool or the user's global environment.
    path = root / ".localassistant.json"
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"설정 파일을 읽을 수 없습니다: {path} ({error})") from error
    if not isinstance(value, dict):
        raise ValueError(f"설정 파일 최상위 값은 객체여야 합니다: {path}")
    return value


def setting(args: argparse.Namespace, config: dict, name: str):
    argument_value = getattr(args, name, None)
    return argument_value if argument_value is not None else config.get(name, DEFAULTS[name])


def cache_key(question: str, model: str, selected: list[Candidate]) -> str:
    """Invalidate cached summaries whenever the question, model, or source changes."""
    digest = hashlib.sha256()
    digest.update(b"local-assistant-v7\0")
    digest.update(model.encode("utf-8"))
    digest.update(b"\0")
    digest.update(question.encode("utf-8"))
    for item in selected:
        digest.update(b"\0")
        digest.update(item.relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(item.text.encode("utf-8"))
        digest.update(b"\0")
        digest.update(getattr(item, "source", item.text).encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(getattr(item, "score", "")).encode("utf-8"))
    return digest.hexdigest()


def copy_to_clipboard(text: str) -> None:
    """Copy Unicode safely on Windows; this avoids Korean console code-page issues."""
    if os.name == "nt":
        # CF_UNICODETEXT through Win32 avoids console code-page corruption.
        cf_unicode_text = 13
        gmem_moveable = 0x0002
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p
        encoded = (text + "\0").encode("utf-16-le")
        handle = kernel32.GlobalAlloc(gmem_moveable, len(encoded))
        if not handle:
            raise OSError("클립보드 메모리를 할당하지 못했습니다.")
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            kernel32.GlobalFree(handle)
            raise OSError("클립보드 메모리를 잠글 수 없습니다.")
        ctypes.memmove(pointer, encoded, len(encoded))
        kernel32.GlobalUnlock(handle)
        if not user32.OpenClipboard(None):
            kernel32.GlobalFree(handle)
            raise OSError("클립보드를 열 수 없습니다.")
        try:
            user32.EmptyClipboard()
            if not user32.SetClipboardData(cf_unicode_text, handle):
                raise OSError("클립보드에 쓸 수 없습니다.")
            handle = None  # Ownership transfers to the system.
        finally:
            user32.CloseClipboard()
            if handle:
                kernel32.GlobalFree(handle)
        return
    command = shutil.which("pbcopy") or shutil.which("xclip")
    if not command:
        raise OSError("지원되는 클립보드 명령을 찾지 못했습니다.")
    subprocess.run([command], input=text.encode("utf-8"), check=True)


def command_doctor(args: argparse.Namespace) -> int:
    executable = shutil.which("ollama")
    if not executable and os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        candidate = Path(local_app_data) / "Programs" / "Ollama" / "ollama.exe" if local_app_data else None
        if candidate and candidate.is_file():
            executable = str(candidate)
    print(f"Python: {sys.version.split()[0]}")
    print(f"Ollama PATH: {executable or '찾을 수 없음 (새 터미널을 열어보세요)'}")
    try:
        tags = ollama_tags()
    except (OSError, urllib.error.URLError) as error:
        print(f"Ollama API: 연결 실패 ({error})")
        return 1
    models = [item.get("name", "") for item in tags.get("models", [])]
    print("Ollama API: 정상")
    print(f"설치된 모델: {', '.join(models) if models else '없음'}")
    print(f"선택 모델 {args.model}: {'준비됨' if args.model in models else '설치 필요'}")
    return 0


@dataclass
class Pack:
    content: str
    output_path: Path
    selected: list[Candidate]
    scanned_files: int
    scanned_tokens: int
    input_tokens: int
    output_tokens: int
    saving: float
    used_model: bool
    model: str
    cache_hit: bool


def atomic_write_text(path: Path, content: str):
    """Avoid partially written summaries if multiple agents or a crash intervene."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".lumi-", delete=False)
    temp = Path(handle.name)
    try:
        with handle:
            handle.write(content)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def generate_pack(
    root: Path,
    question: str,
    model: str,
    output: str,
    max_files: int,
    max_chars: int,
    max_chars_per_file: int,
    max_file_bytes: int,
    no_model: bool,
    no_cache: bool,
    *, only_paths=None, ignored_dirs=None, score_cache=None, output_dir: Path | None = None,
) -> Pack:
    """Build a context pack; shared by the CLI and the MCP server so both stay in sync."""
    output_path = resolve_output(root, output, output_dir=output_dir)
    if ignored_dirs is None:
        _, _, ignored_dirs, only_paths = lumi_scope.scan_scope(
            root, configured=load_config(root).get("profile"),
            base_dirs=IGNORED_DIRS, only_paths=only_paths,
        )
    selected, scanned_files, scanned_tokens = select_candidates(
        root, question, max_files, max_chars, max_chars_per_file, max_file_bytes,
        only_paths=only_paths, ignored_dirs=ignored_dirs, score_cache=score_cache
    )
    if not selected:
        raise LookupError("질문과 관련된 텍스트 파일을 찾지 못했습니다.")

    source_context = build_source_context(selected)
    used_model = not no_model
    key = cache_key(question, model, selected)
    # Shared summaries stay in the private Lumi home, not in Git worktrees.
    # Cache identity includes the question, model, selected text and full source hashes.
    cache = None
    content = None
    if used_model and not no_cache:
        import sqlite3
        from lumi_cache import SummaryCache
        try:
            cache = SummaryCache(root)
            content = cache.get(key)
        except (OSError, sqlite3.Error):
            cache = None  # cache faults do not block the underlying task
    if content is not None and lumi_scope.contains_secret(content):
        content = None
    cache_hit = content is not None
    if not cache_hit:
        content = model_pack(question, selected, model) if used_model else deterministic_pack(question, selected)
        if lumi_scope.contains_secret(content):
            content = deterministic_pack(question, selected)
        if cache is not None:
            try:
                cache.put(key, content)
            except (OSError, sqlite3.Error):
                pass

    input_tokens = estimate_tokens(source_context)
    output_tokens = estimate_tokens(content)
    saving = max(0.0, (1 - output_tokens / input_tokens) * 100) if input_tokens else 0.0
    evidence_index = "\n".join(f"- `{item.relative}` (relevance {item.score})" for item in selected)
    metadata = (
        "\n\n---\n"
        "## Evidence index\n\n"
        f"{evidence_index}\n\n"
        "## Context pack metrics\n\n"
        f"- Root: `{root}`\n"
        f"- Scanned: {scanned_files} files / ~{scanned_tokens:,} estimated tokens\n"
        f"- Selected: {len(selected)} files / ~{input_tokens:,} estimated tokens\n"
        f"- Pack: ~{output_tokens:,} estimated tokens\n"
        f"- Local compression saving: ~{saving:.1f}%\n"
        f"- Model: `{model if used_model else 'none (deterministic excerpts)'}`\n"
        f"- Cache: `{'hit' if cache_hit else 'miss' if used_model and not no_cache else 'disabled'}`\n"
    )
    # Recheck after model work, immediately before touching the filesystem.
    output_path = resolve_output(root, output, output_dir=output_dir)
    final_content = content + metadata
    atomic_write_text(output_path, final_content)

    return Pack(
        content=final_content,
        output_path=output_path,
        selected=selected,
        scanned_files=scanned_files,
        scanned_tokens=scanned_tokens,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        saving=saving,
        used_model=used_model,
        model=model,
        cache_hit=cache_hit,
    )


def command_pack(args: argparse.Namespace) -> int:
    root = Path(args.path).expanduser().resolve()
    if not root.is_dir():
        print(f"프로젝트 경로를 찾을 수 없습니다: {root}", file=sys.stderr)
        return 2

    try:
        config = load_config(root)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    model = setting(args, config, "model")
    output = setting(args, config, "output")
    max_files = int(setting(args, config, "max_files"))
    max_chars = int(setting(args, config, "max_chars"))
    max_chars_per_file = int(setting(args, config, "max_chars_per_file"))
    max_file_bytes = int(setting(args, config, "max_file_bytes"))
    if min(max_files, max_chars, max_chars_per_file, max_file_bytes) <= 0:
        print("파일 및 크기 제한은 0보다 커야 합니다.", file=sys.stderr)
        return 2

    try:
        pack = generate_pack(
            root, args.question, model, output, max_files, max_chars,
            max_chars_per_file, max_file_bytes, args.no_model, args.no_cache,
        )
    except LookupError as error:
        print(str(error), file=sys.stderr)
        return 3
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    except (OSError, KeyError, urllib.error.URLError, json.JSONDecodeError) as error:
        print(f"Ollama 호출 실패: {error}", file=sys.stderr)
        print("--no-model 옵션으로 파일 선별만 실행할 수 있습니다.", file=sys.stderr)
        return 4

    if args.copy:
        try:
            copy_to_clipboard(pack.content)
        except OSError as error:
            print(f"컨텍스트 팩은 생성했지만 클립보드 복사에 실패했습니다: {error}", file=sys.stderr)
            return 5

    print(f"컨텍스트 팩 생성: {pack.output_path}")
    print(f"선별 입력: ~{pack.input_tokens:,} tokens → 결과: ~{pack.output_tokens:,} tokens ({pack.saving:.1f}% 절감)")
    if args.copy:
        print("컨텍스트 팩을 클립보드에 복사했습니다.")
    if pack.cache_hit:
        print("동일한 입력의 로컬 모델 캐시를 재사용했습니다.")
    print("선택 파일:")
    for item in pack.selected:
        print(f"  {item.score:>3}  {item.relative}")
    return 0


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local context compressor for Codex and Claude Code")
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor = subparsers.add_parser("doctor", help="Ollama 연결과 모델 설치 상태 확인")
    doctor.add_argument("--model", default="qwen2.5-coder:7b")
    doctor.set_defaults(func=command_doctor)

    pack = subparsers.add_parser("pack", help="질문에 맞는 작은 컨텍스트 팩 생성")
    pack.add_argument("--question", required=True)
    pack.add_argument("--path", default=".")
    pack.add_argument("--model")
    pack.add_argument("--output")
    pack.add_argument("--no-model", action="store_true")
    pack.add_argument("--no-cache", action="store_true")
    pack.add_argument("--copy", action="store_true")
    pack.add_argument("--max-files", type=int)
    pack.add_argument("--max-chars", type=int)
    pack.add_argument("--max-chars-per-file", type=int)
    pack.add_argument("--max-file-bytes", type=int)
    pack.set_defaults(func=command_pack)
    return parser


def main() -> int:
    args = make_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

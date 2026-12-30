#!/usr/bin/env python3
"""Lumi MCP server that exposes the local Ollama helpers to Claude Code.

Register this as a project MCP server (see .mcp.json) so Claude Code can call
the local model directly for simple, self-contained work instead of spending
its own context and cloud usage on it. Repository-wide scanning and first-pass
summarizing then happen on the local machine via local_ai_pack.
"""

from __future__ import annotations

import json
import sqlite3
import urllib.error
from pathlib import Path

from mcp.server.fastmcp import FastMCP

import local_assistant as la
import lumi_hybrid as hybrid
import lumi_find
from lumi_queue import home, Storage
from lumi_crypto import open_envelope
from lumi_runtime import queue_access, submit


def metric_store():
    return Storage(home() / "runtime.sqlite")


def record_pack(result):
    try:
        m = result.metrics()
        metric_store().record(result.mode, m["legacy_pack_estimated_tokens"],
                              m["delivered_estimated_tokens"], cache_hit=m["cache_hit"])
    except (OSError, ValueError, sqlite3.Error):
        pass  # Metrics must never prevent local assistance.


mcp = FastMCP("lumi")
ASK_OUTPUT_TOKENS = 1500


@mcp.tool()
def local_ai_doctor(model: str = la.DEFAULTS["model"]) -> str:
    """Lumi: check whether Ollama is reachable and whether `model` is installed.

    Call this if a local_ai_ask or local_ai_pack call fails, to see whether
    Ollama needs to be started (`ollama serve`) or the model needs to be
    pulled (`ollama pull <model>`).
    """
    try:
        tags = la.ollama_tags()
    except (OSError, urllib.error.URLError) as error:
        return f"Ollama API: 연결 실패 ({error}). 'ollama serve'가 실행 중인지 확인하세요."
    models = [item.get("name", "") for item in tags.get("models", [])]
    lines = [
        "Ollama API: 정상",
        f"설치된 모델: {', '.join(models) if models else '없음'}",
        f"선택 모델 {model}: {'준비됨' if model in models else f'설치 필요 (ollama pull {model})'}",
    ]
    return "\n".join(lines)


@mcp.tool()
def local_ai_ask(question: str, model: str = la.DEFAULTS["model"]) -> str:
    """Lumi: answer a short, self-contained question with local Ollama.

    Use this for simple work that does not need the current repository's
    files: quick explanations, syntax/API questions, wording or format
    conversions, or other lookups a small local model can answer on its own.
    This keeps trivial work off Claude Code's own context and cloud usage.
    Do NOT use it for questions that depend on this project's actual code -
    use local_ai_pack for those instead.
    """
    if not hybrid.local_ready(model):
        return "로컬 모델 준비되지 않음. local_ai_doctor로 상태를 확인하세요."
    try:
        result = la.ollama_request(
            "/api/generate",
            {
                "model": model,
                "prompt": question,
                "stream": False,
                "options": {
                    "temperature": 0.2,
                    "num_predict": ASK_OUTPUT_TOKENS,
                    "num_ctx": la.context_size(question, ASK_OUTPUT_TOKENS),
                },
            },
        )
    except (OSError, urllib.error.URLError) as error:
        return f"로컬 Ollama 호출 실패: {error}. local_ai_doctor로 상태를 확인하세요."
    try:
        metric_store().record("local_ask", input_tokens=result.get("prompt_eval_count"),
                              output_tokens=result.get("eval_count"))
    except (OSError, ValueError, sqlite3.Error):
        pass
    return result["response"].strip()


@mcp.tool()
def local_ai_pack(
    question: str,
    path: str = ".",
    model: str | None = None,
    max_files: int | None = None,
    max_chars: int | None = None,
    no_model: bool = False,
    profile: str = "auto",
    base: str | None = None,
    incremental: bool = True,
) -> str:
    """Lumi: scan a project locally and return a compact evidence-based pack.

    Ranks the repository's files against `question`, then has the local
    Ollama model (or, if no_model=True, raw excerpts) summarize only the
    relevant code, tests, docs, and config. Use this before answering
    questions that need real repository evidence, so file scanning and
    first-pass summarizing happen on the local machine instead of consuming
    Claude Code's own context budget. The result is a summary for
    orientation - verify referenced paths and excerpts against the actual
    files before editing anything. Auto profile detects source-bearing dist;
    select a specific profile only when automatic detection is unsuitable.
    """
    root = Path(path).expanduser().resolve()
    if not root.is_dir():
        return f"프로젝트 경로를 찾을 수 없습니다: {root}"

    try:
        result = hybrid.build(root, question, model=model, max_files=max_files,
                              max_chars=max_chars, no_model=no_model,profile_name=profile,base=base,incremental=incremental)
    except (LookupError, OSError, KeyError, ValueError, TypeError) as error:
        return f"루미 컨텍스트 팩 실패: {error}"

    record_pack(result)
    return result.wire_content()


@mcp.tool()
def local_ai_find(term: str, path: str = ".", profile: str = "auto", limit: int = 25) -> str:
    """Find an exact class/function/identifier locally using ripgrep or Python.

    Returns only safe relative file paths and line numbers, not source text.
    No local model or cloud call. Use this when the identifier is known;
    inspect the indicated lines before editing.
    """
    import time
    start=time.monotonic()
    try:
        result=lumi_find.find(Path(path),term,profile_name=profile,limit=limit)
        try:
            metric_store().record_operation("locator","completed",time.monotonic()-start,len(result["hits"]))
        except (OSError,ValueError,sqlite3.Error):
            pass
        return json.dumps(result,ensure_ascii=False)
    except (OSError, ValueError):
        return "Lumi lookup failed; check path, profile and literal identifier."


@mcp.tool()
def local_ai_symbols(term: str, path: str = ".", profile: str = "auto", limit: int = 30) -> str:
    """Find indexed local symbols and relative import edges; no source/model call."""
    import lumi_index
    import time
    start = time.monotonic()
    try:
        result=lumi_index.lookup(Path(path),term,limit,profile)
        try:
            metric_store().record_operation("index","completed",time.monotonic()-start,len(result["hits"]))
        except (OSError,ValueError,sqlite3.Error):
            pass
        return json.dumps(result,ensure_ascii=False)
    except (OSError,ValueError,sqlite3.Error):
        return "Symbol lookup unavailable; use local_ai_find."


@mcp.tool()
def local_ai_test_plan(project: str, base: str = "HEAD", release: bool = False) -> str:
    """Read-only plan for a PC-configured project. Does not run any tests."""
    import lumi_worker
    import lumi_impact
    import subprocess
    try:
        root,entry=lumi_worker.project(lumi_worker.config(),project,False)
        return json.dumps(lumi_impact.plan(root,entry,base,release=release),ensure_ascii=False)
    except (OSError,ValueError,sqlite3.Error,subprocess.SubprocessError):
        return "Test plan unavailable; verify trusted project registration."


@mcp.tool()
def local_ai_task_route(kind: str, model: str = la.DEFAULTS["model"], urgent: bool = False,
                        cloud_authorized: bool = False, estimated_tokens: int = 0,
                        remaining_tokens: int = 0) -> str:
    """Deterministic-first local work routing. Advisory; never submits or spends."""
    from lumi_hybrid_policy import task_route
    try:
        ready = hybrid.local_ready(model) if kind in {"draft","context","architecture","complex_review"} else False
        return json.dumps(task_route(kind,local_ready=ready,
                                     urgent=urgent,cloud_authorized=cloud_authorized,
                                     estimated_tokens=estimated_tokens,remaining_tokens=remaining_tokens))
    except ValueError:
        return "Unsupported task kind or invalid budget."


@mcp.tool()
def local_ai_route(
    model: str = la.DEFAULTS["model"],
    requires_cloud: bool = False,
    urgent: bool = False,
    estimated_tokens: int = 0,
    cloud_authorized: bool = False,
    remaining_tokens: int = 0,
) -> str:
    """Preview a route using PC model readiness, urgency, and token budget.

    This is advisory: never executes cloud requests, reserves budget, or
    submits jobs. cloud_authorized must reflect explicit user approval.
    A queue result means defer the task, not that it has been persisted.
    """
    return json.dumps(hybrid.plan(model, requires_cloud=requires_cloud,
                                  urgent=urgent, estimated_tokens=estimated_tokens,
                                  cloud_authorized=cloud_authorized,
                                  remaining_tokens=remaining_tokens), ensure_ascii=False)


@mcp.tool()
def local_ai_submit(kind: str, project: str = "", question: str = "",
                    no_model: bool = False, remote: bool = False) -> str:
    """Submit encrypted local-only work: doctor, pack, ask, github, handoff. Project
    aliases and remote access must already be permitted by the PC owner.
    Does not run cloud calls or modify source files. Poll local_ai_status.
    """
    if kind not in {"doctor", "pack", "ask", "github", "handoff"}:
        return "Unsupported job kind"
    try:
        queue, key, _, _ = queue_access(remote)
        payload = {"kind": kind, "no_model": no_model}
        if project: payload["project"] = project
        if question: payload["question"] = question
        return json.dumps(submit(queue, key, payload, remote=remote), ensure_ascii=False)
    except (OSError, ValueError, RuntimeError):
        return "Queue unavailable or submission rejected; use runtime CLI to inspect."


@mcp.tool()
def local_ai_status(job_id: str, remote: bool = False) -> str:
    """Read a job state and decrypt its result locally; never triggers execution."""
    try:
        queue, key, _, _ = queue_access(remote)
        value = queue.status(job_id)
        if value and value.get("result"):
            value["result"] = open_envelope(job_id, "result", value["result"], key)
        return json.dumps(value, ensure_ascii=False)
    except Exception:
        return "Job unavailable or result authentication failed."


@mcp.tool()
def local_ai_metrics() -> str:
    """Return numeric usage summaries; no question, path, code or secret is logged."""
    return json.dumps(metric_store().metrics(), ensure_ascii=False)


if __name__ == "__main__":
    mcp.run()

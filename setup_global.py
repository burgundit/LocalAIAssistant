#!/usr/bin/env python3
"""Connect Lumi to Claude Code and Codex once, for every project on this PC.

Writes a short, marked rule block to each agent's personal instruction file and
registers the MCP server at user scope. Run again to update, --remove to undo
the rule block. Text outside the markers is never changed.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

BEGIN = "<!-- lumi:begin -->"
END = "<!-- lumi:end -->"
SERVER_NAME = "local-ai-assistant"
SERVER = Path(__file__).resolve().with_name("local_ai_mcp_server.py")

# This block is loaded into every session, so every extra line costs tokens.
RULES = """## 토큰 절약과 루미(로컬 AI)

- 위치를 모르는 저장소 탐색은 `local_ai_pack`을 먼저 씁니다. `path`는 저장소 루트 절대경로, `question`에는 클래스·함수·파일명 같은 실제 식별자를 넣습니다.
- 식별자를 알면 `rg -n` 또는 `local_ai_find`로 파일·줄 번호를 찾고 필요한 줄만 읽습니다. 긴 문서는 통째로 읽지 않습니다.
- 구조 탐색은 `local_ai_symbols`, 저장소 전체 문맥은 `local_ai_pack`; 변경 테스트 선택은 `local_ai_test_plan`을 활용하되 출시 검사는 모두 실행합니다.
- 프로필은 기본 자동 선택입니다. 수정 전 현재 HEAD·이슈·다른 작업자의 PR을 확인하고 작업 범위를 분리합니다. 로컬 작업 충돌은 `lumi_dev.py`의 임대로 추가 예방합니다.
- 저장소 파일이 필요 없는 긴 초안·형식 변환은 `local_ai_ask`를 씁니다. 한두 문장으로 끝나는 답은 바로 답합니다.
- 루미 결과는 탐색용입니다. 수정하거나 단정하기 전에 원본의 해당 부분을 확인합니다.
- 루미 도구가 없거나 실패하면 일반 검색으로 진행합니다. 실패 원인은 `local_ai_doctor`로 한 번만 확인합니다."""

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def without_block(text: str) -> str:
    start, end = text.find(BEGIN), text.find(END)
    if start == -1 and end == -1:
        return text
    if start == -1 or end < start:
        raise ValueError("루미 표시(lumi:begin/end)가 짝이 맞지 않습니다. 직접 확인해 주세요.")
    before, after = text[:start].rstrip(), text[end + len(END):].strip()
    return "\n\n".join(part for part in (before, after) if part) + ("\n" if before or after else "")


def update_text(text: str, remove: bool = False) -> str:
    rest = without_block(text)
    if remove:
        return rest
    block = f"{BEGIN}\n{RULES}\n{END}\n"
    return f"{rest.rstrip()}\n\n{block}" if rest.strip() else block


def update_file(path: Path, remove: bool = False) -> bool:
    """Return True if the file changed; keep its line endings and BOM."""
    raw = path.read_bytes().decode("utf-8") if path.is_file() else ""
    newline = "\r\n" if "\r\n" in raw else "\n"
    old = raw.replace("\r\n", "\n")
    new = update_text(old, remove)
    if new == old:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(new.replace("\n", newline).encode("utf-8"))
    return True


def server_ready() -> bool:
    """Check the real import: mcp 2.x is installed but cannot run this server."""
    try:
        from mcp.server.fastmcp import FastMCP  # noqa: F401
    except ImportError:
        return False
    return True


def register(agent: str) -> str:
    """Register the MCP server unless this agent already has it under any name."""
    executable = shutil.which(agent)
    if not executable:
        return "설치되어 있지 않아 MCP 등록을 건너뜀"

    def run(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([executable, "mcp", *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", cwd=Path.home(), timeout=120)

    try:
        if SERVER.name in run("list").stdout:
            return "MCP 이미 등록됨"
        scope = ["--scope", "user"] if agent == "claude" else []
        result = run("add", *scope, SERVER_NAME, "--", sys.executable, str(SERVER))
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"MCP 등록 실패: {error}"
    if result.returncode:
        return f"MCP 등록 실패: {(result.stderr or result.stdout).strip()}"
    return "MCP 등록 완료"


def main() -> int:
    parser = argparse.ArgumentParser(description="루미를 이 PC의 모든 프로젝트에 연결")
    parser.add_argument("--remove", action="store_true", help="개인 지침에서 루미 규칙 제거 (MCP 등록은 유지)")
    args = parser.parse_args()

    if not args.remove and not server_ready():
        print("먼저 실행하세요: python -m pip install -r requirements.txt", file=sys.stderr)
        return 1

    home = Path.home()
    targets = {
        "claude": Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "CLAUDE.md",
        "codex": Path(os.environ.get("CODEX_HOME") or home / ".codex") / "AGENTS.md",
    }
    failed = False
    for agent, path in targets.items():
        try:
            changed = update_file(path, args.remove)
        except (OSError, ValueError) as error:
            print(f"{agent}: 지침 수정 실패 ({path}): {error}")
            failed = True
            continue
        print(f"{agent}: 지침 {'변경됨' if changed else '변경 없음'} ({path})")
        if not args.remove:
            status = register(agent)
            failed |= "실패" in status
            print(f"{agent}: {status}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())

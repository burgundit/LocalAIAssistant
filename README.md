# Lumi (루미) for Codex & Claude Code

**LUMI = Local Understanding & Model Interface**

로컬에서 프로젝트를 먼저 이해하고, 필요한 내용만 코딩 에이전트에 연결한다는 뜻입니다.

> Ollama를 이용해 프로젝트를 먼저 정리하고, Codex나 Claude Code에는 필요한 내용만 넘기는 작은 도구입니다.

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Ollama](https://img.shields.io/badge/Ollama-local_AI-black)](https://ollama.com/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Lumi(루미)**는 프로젝트 폴더를 훑어 질문과 관련 있는 코드·테스트·문서만 골라 줍니다. Ollama가 그 내용을 짧게 정리하면, 그 결과를 Codex나 Claude Code에 붙여 넣어 작업을 이어갈 수 있습니다. 별도 서버나 API 키 없이 Windows PowerShell에서 실행합니다. 저장소 이름은 검색을 위해 `LocalAIAssistant`로 유지합니다.

English: A small Windows tool that finds the relevant files in a project, summarizes them with Ollama, and prepares a short handoff for Codex or Claude Code.

설치와 Codex·Claude Code 연결을 처음부터 따라 하려면 [SETUP.md](SETUP.md)를 보세요. 터미널에서는 `lumi`라고 부르면 됩니다.

PowerShell 프로필을 설정하면 `lumi`라고 짧게 호출할 수 있습니다.

Claude Code와는 복사·붙여넣기 없이 MCP 서버(`local_ai_mcp_server.py`)로 바로 연동할 수도 있습니다.
등록해 두면 저장소 파일이 필요 없는 간단한 질문은 Claude Code가 로컬 Ollama에 바로 위임하고,
저장소 근거가 필요한 질문만 컨텍스트 팩을 거쳐 처리합니다. 자세한 설정은 [SETUP.md](SETUP.md)의
"Claude Code 자동 연동" 절을 참고하세요.

모든 프로젝트에서 Claude Code와 Codex가 루미를 쓰게 하려면 한 번만 실행합니다.

```powershell
python -m pip install -r requirements.txt
python setup_global.py
```

## 이런 분에게 적합합니다

- Ollama를 처음 설치하고 어디에 활용할지 찾는 분
- Codex 또는 Claude Code의 토큰 사용량과 비용을 줄이고 싶은 분
- 로컬 AI 코딩 도우미를 복잡한 서버 없이 사용하고 싶은 분
- 큰 프로젝트에서 관련 파일만 골라 AI에게 전달하고 싶은 분

파일 탐색과 첫 요약은 내 PC에서 처리합니다. 최종 수정과 테스트 판단은 평소 쓰던 Codex 또는 Claude Code에서 진행하면 됩니다.

## 3분 만에 시작하기

### 1. 준비물

- Windows 11
- Python 3.11 이상
- [Ollama for Windows](https://ollama.com/download/windows)

### 2. 무료 코딩 모델 설치

```powershell
ollama pull qwen2.5-coder:7b
```

### 3. 저장소 내려받기 및 실행

```powershell
git clone https://github.com/burgundit/LocalAIAssistant.git
cd LocalAIAssistant

.\Ask-LocalAssistant.ps1 `
  -Question "로그인 오류의 원인과 확인할 테스트를 요약해줘" `
  -Path C:\path\to\your-project `
  -Copy
```

PowerShell 프로필을 설정한 뒤에는 더 짧게 쓸 수 있습니다.

```powershell
lumi -Question "로그인 오류와 관련된 파일을 찾아줘" -Path C:\path\to\project -Copy
```

생성된 요약은 `.local-ai\context-pack.md`에 저장되고 클립보드에도 복사됩니다.
보안을 위해 사용자 지정 출력도 프로젝트의 `.local-ai` 바로 아래 Markdown 파일만 허용하며, 외부 경로·심볼릭 링크는 거부합니다. Codex나 Claude Code 채팅에 붙여 넣으면 됩니다.

처음이라면 `-Question`에는 “무엇을 알고 싶은지”를 자연스럽게 적으면 됩니다. 예를 들어 `로그인 오류의 원인과 관련 테스트를 찾아줘`처럼 작성할 수 있습니다. 도구가 파일을 수정하거나 명령을 실행하지는 않습니다.

## 무엇이 절약되나요?

```text
전체 프로젝트 파일
        ↓ 로컬 검색
관련 코드·테스트·문서만 선택
        ↓ Ollama 로컬 요약
작은 컨텍스트 팩
        ↓
Codex / Claude Code에 전달
```

261개 파일 프로젝트에서 전체 후보를 훑은 뒤 7개 파일만 골랐고, 최종 팩은 약 425 추정 토큰이었습니다. 수치는 문자 수를 바탕으로 한 대략적인 비교값입니다.

## 권장 환경과 모델

- Windows 11
- Python 3.11 이상
- Ollama
- 첫 모델: `qwen2.5-coder:7b`

RTX 5070 12GB에서는 7B 모델이 속도와 품질의 균형이 좋습니다.

### PC 사양별 권장값

아래는 시작점을 정하기 위한 범위입니다. 실제 속도는 CPU, 저장장치, Ollama 설정에 따라 달라집니다.

| PC 범위 | 예시 | 시작 모델 | 권장 설정 |
| --- | --- | --- | --- |
| CPU 전용·입문 | RAM 16GB, GPU 없음 | `qwen2.5-coder:3b` | `max-chars 30000` |
| 보급형 GPU | VRAM 6–8GB, RAM 16GB | `qwen2.5-coder:7b` | `max-chars 50000` |
| 일반적인 추천 | VRAM 10–12GB, RAM 32GB | `qwen2.5-coder:7b` | 기본값 그대로 사용 |
| 고사양 | VRAM 16GB 이상, RAM 32–64GB | `qwen2.5-coder:14b` 또는 최신 Ollama 권장 모델 | 모델별 컨텍스트 한도 확인 |

입문 PC에서 모델을 바꾸려면 다음처럼 실행합니다.

```powershell
ollama pull qwen2.5-coder:3b
.\Ask-LocalAssistant.ps1 -Question "설정 로딩 흐름을 찾아줘" -Path C:\path\to\project -Model qwen2.5-coder:3b -MaxChars 30000 -Copy
```

고사양 PC에서 14B 모델을 쓰려면 먼저 모델을 받고 같은 방식으로 `-Model qwen2.5-coder:14b`를 지정합니다. 느리거나 메모리가 부족하면 7B로 돌아오면 됩니다.

## 기본 사용법

새 PowerShell을 열고 다음을 실행합니다.

```powershell
ollama pull qwen2.5-coder:7b
.\Start-LocalAssistant.ps1 -Doctor
.\Ask-LocalAssistant.ps1 -Question "전투 시작 흐름과 관련된 파일을 찾아 요약해줘" -Path C:\path\to\project
```

결과는 기본적으로 현재 폴더의 `.local-ai\context-pack.md`에 저장됩니다. 이 파일의 내용만 Codex 또는 Claude Code에 전달하면 됩니다.

바로 붙여 넣으려면 `-Copy`를 추가합니다.

```powershell
.\Ask-LocalAssistant.ps1 -Question "테스트 실패 원인을 압축해줘" -Path C:\path\to\project -Copy
```

## 동작 방식

1. 질문에서 검색어를 추출합니다.
2. 파일명, 경로, 파일 내용의 검색어 일치도를 계산합니다.
3. 점수가 높은 파일만 읽고, 긴 파일은 질문과 맞는 부분을 줄 번호와 함께 뽑습니다.
4. Ollama가 코드 사실, 관련 심볼, 위험, 확인할 테스트 중심으로 압축합니다.
5. 원본 후보 크기와 최종 컨텍스트 팩의 추정 토큰 수를 비교합니다.

기본값은 관련 파일 5개, 총 80,000자, 파일당 20,000자입니다. 파일이 부족하면 `-MaxFiles 10`처럼 늘립니다. 32K 컨텍스트 모델에 프롬프트와 출력 여유를 남기면서 큰 문서 하나가 예산을 독점하지 않게 합니다.

`.env`, 자격 증명 JSON, 로컬 설정, 개인키·인증서 파일은 기본적으로 읽지 않습니다.

### 파일별 역할

- `local_assistant.py`: 파일 검색, 관련도 계산, Ollama 호출, 요약·캐시 생성
- `local_ai_mcp_server.py`: 같은 기능을 MCP 도구(`local_ai_ask`, `local_ai_pack`, `local_ai_doctor`)로 Claude Code에 노출
- `setup_global.py`: 이 PC의 모든 프로젝트에서 Claude Code와 Codex가 루미를 쓰도록 한 번에 연결
- `.mcp.json`: 이 저장소 안에서 바로 MCP 서버를 등록해 볼 수 있는 예시 설정
- `Ask-LocalAssistant.ps1`: 초보자가 PowerShell에서 질문을 입력하는 실행 래퍼
- `Start-LocalAssistant.ps1`: Python·Ollama 연결과 모델 설치 상태 점검
- `.localassistant.example.json`: 프로젝트별 파일 수·컨텍스트 크기 설정 예시
- `requirements.txt`: MCP 서버 실행에 필요한 Python 패키지 목록
- `test_local_assistant.py`: 검색, 보안 제외, 캐시 키 등 핵심 동작 테스트

## 명령 예시

```powershell
# 환경 점검
python .\local_assistant.py doctor

# Ollama를 사용해 컨텍스트 팩 생성
python .\local_assistant.py pack --path C:\path\to\project --question "로그인 오류 원인을 찾아줘"

# 모델 없이 파일 선별 결과만 확인
python .\local_assistant.py pack --path . --question "설정 로딩" --no-model

# 출력 위치와 모델 변경
python .\local_assistant.py pack --path . --question "테스트 실패 분석" --model qwen2.5-coder:7b --output .local-ai\test-failure.md
```

같은 질문과 동일한 파일 내용으로 다시 실행하면 로컬 모델 응답 캐시를 사용합니다. 강제로 다시 생성하려면 `-NoCache` 또는 `--no-cache`를 사용합니다.

프로젝트별 제한을 바꾸려면 `.localassistant.example.json`을 대상 프로젝트의 `.localassistant.json`으로 복사한 뒤 값을 조정합니다. 명령행 옵션이 설정 파일보다 우선합니다.

## 토큰 절감의 의미

표시되는 토큰은 문자 수 기반 추정치입니다. 실제 Codex/Claude 토큰 수와 정확히 같지는 않지만, 전체 파일을 전달했을 때와 압축 팩을 전달했을 때의 상대적인 크기를 확인하는 용도입니다.

로컬 모델의 출력은 참고 자료입니다. 파일 수정, Git 작업, 테스트 실행과 최종 판단은 Codex 또는 Claude Code에서 수행하는 것을 권장합니다.

## Lumi 2.0 하이브리드 통합 (1단계)

기존 CLI, 전역 MCP 설치, 파일 검색·요약 캐시를 유지합니다. Claude Code와
Codex의 기존 `local_ai_pack`은 선택된 Ollama 모델이 준비되어 있으면 로컬 요약을
사용하고, PC의 모델이 없거나 호출이 실패하면 근거 발췌로 이어갑니다.
전달되는 MCP 응답에는 중복 메트릭과 절대 프로젝트 경로를 빼고, 전체 컨텍스트 팩은
기존 로컬 출력 파일에 남깁니다. 링크된 파일·폴더와 `.env.*`는 검색에서 제외합니다.
일반 코드 안에 포함된 비밀값까지 자동으로 검출하는 기능은 아니므로 민감한
프로젝트는 별도 검토가 필요합니다.

```powershell
python lumi_hybrid.py pack --path . --question "cache_key 동작 확인"
python lumi_hybrid.py plan --requires-cloud --urgent --estimated-tokens 2000 --remaining-tokens 10000
python -m unittest discover -v
python benchmark_hybrid.py
```

`local_ai_route` 및 `plan`은 로컬 모델 준비 여부, 긴급성, 명시적 클라우드
허용 및 추정 예산을 기준으로 실행 경로만 추천합니다. 허용 입력은 사용자의 실제
승인을 대신하지 않습니다. `cloud`는 클라우드 호출을, `queue`는 영속 큐 등록을
실행했다는 뜻이 아닙니다. 이 버전은 유료 API 호출, 예산 차감, 원격 작업 실행,
Wake-on-LAN을 구현하지 않습니다. PC에 최신 코드를 받은 뒤 기존 MCP 세션을
재시작해야 변경 사항이 반영됩니다.

벤치마크는 합성 소스와 기존 팩 전체 문자 추정치 대비 실제 전달한 압축 응답의
추정 토큰을 비교하며, 증거 심볼 보존도 검사합니다. 계정의 청구 토큰·실제 사용량
절감률은 측정하지 않습니다.

## Lumi 2.0 런타임

[실행 체계와 PC 검증 가이드](LUMI_RUNTIME.md)를 참고하세요. 암호화된 영속 큐,
worker 임대/회복, 로컬 우선 라우팅, 선택적 유료 API 예산·정산, Git diff/증분
캐시, 프로젝트 프로필, 로컬 테스트 어댑터, 읽기 전용 GitHub 인수인계,
MCP 큐 도구, 로컬 사용량 대시보드, Windows 작업 예약 및 선택적 WOL을
포함합니다. 원격·클라우드 기능은 기본 비활성입니다.

# Lumi 2.0 실행 체계

기본 실행은 로컬입니다. 공개 코드 저장소는 프로그램과 합성 테스트만 관리하며,
작업 질문·결과·인증 정보·개인 프로젝트 경로를 GitHub에 저장하지 않습니다.
이 문서의 예시 경로와 프로젝트 별칭은 임의 예시입니다.

## 1. Windows PC에서 설치와 검증

기존 Lumi 저장소를 최신 main으로 업데이트하고, 기존 Claude Code/Codex 세션을
종료한 뒤 다시 열어 MCP 도구를 갱신합니다.

```powershell
python -m pip install -r requirements.txt
python lumi_runtime.py init
python lumi_runtime.py doctor
python -m unittest discover -v
python verify_lumi_pc.py --model qwen2.5-coder:7b
```

또는 `powershell -NoProfile -File .\Verify-LumiPC.ps1 -InstallDependencies`로
설치·검증을 한 번에 진행합니다. 보고서는 기본적으로 사용자 폴더
`$HOME/.lumi/lumi-pc-report.json`에 저장합니다. 모델이 준비되면 5개 합성 증거
질문에 전체 원문 및 압축 팩을 각각 입력하여 Ollama의 실제
`prompt_eval_count`, `eval_count`, 정답률과 실행 시간을 비교합니다.
Ollama가 없거나 모델이 준비되지 않으면 실패를 명시하고 수치를 만들지 않습니다.
이 수치는 로컬 모델 사용량이며 ChatGPT/Claude 구독 계정의 차감량은 아닙니다.

## 2. 사용자 전용 설정

`init`은 기본 사용자 폴더 `~/.lumi`에 비밀값 파일과 구성 파일을 한 번만
생성합니다. 기존 파일은 덮어쓰지 않습니다. 조직의 자료나 개인 정보를
원격 작업에 넣지 마십시오. 다음은 `config.json` 예시입니다.

```json
{
  "model": "qwen2.5-coder:7b",
  "projects": {
    "web": {
      "path": "C:/projects/example-web",
      "profile": "web-game",
      "allow_remote_read": false,
      "node_tests": ["example.test.mjs"]
    },
    "story": {
      "path": "C:/projects/example-story",
      "profile": "canon",
      "allow_remote_read": false,
      "validator": "validate_canon.py"
    }
  },
  "allow_remote_ask": false,
  "cloud": {"enabled": false, "provider": "", "model": ""},
  "relay_url": "",
  "wake": {}
}
```

로컬 MCP/CLI는 기본 `auto` 프로필을 사용하며 `default`, `web-game`, `unity`, `canon`을 명시할 수 있습니다. `.localassistant.json`에 `"profile": "web-game"`처럼 지정하면 자동 선택보다 우선합니다. 원격 작업자는 기존대로 사용자 설정의 명시 프로필만 사용합니다.
웹 프로필만 `dist`를 포함합니다. Git 작업 트리는 추적 파일과 Git이 무시하지 않는 신규 파일만 읽고, 비밀 경로·고신뢰 비밀값 패턴·링크는 제외합니다. 추적된 파일도 비밀 검사 대상이며, 패턴 검사가 모든 비밀정보를 탐지한다는 보장은 없습니다. 회사·개인 자료의 검색 및 전송은 허용된 별칭/경로에서만 하십시오.
프로필·경로는 사용자 PC에서 설정하고 원격 요청은 별칭만 지정합니다.
로컬 테스트 어댑터는 PC 사용자가 명시적으로 실행할 때만 동작하며,
원격 큐에서 테스트/임의 명령 실행을 허용하지 않습니다.

```powershell
python lumi_hybrid.py pack --path C:/projects/example-web --profile web-game --base HEAD --incremental --question "retry_save"
python lumi_runtime.py project-test web --approve
python lumi_runtime.py project-test story --approve
python lumi_runtime.py dashboard
```

Git diff는 기준 커밋과 현재 작업 트리의 변경 경로 및 무시되지 않은 새 파일을
제한합니다. 증분 캐시는 전체 소스 해시와 검색 점수·추정 토큰 수만 저장하며
동일 크기/수정 시각 변경도 감지합니다. 모델 요약 캐시는 기존 방식으로 재사용되며
원문과 검색 결과 수정 시 키가 달라집니다. 대시보드는 집계 수치만 저장합니다.

## 3. 영속 작업 큐와 Windows 백그라운드

```powershell
python lumi_runtime.py submit --kind pack --project web --question "retry_save" --no-model
python lumi_runtime.py worker --once
python lumi_runtime.py status <job-id>
python lumi_runtime.py health
powershell -NoProfile -File .\Install-LumiWorker.ps1
```

작업 상태는 SQLite WAL에 저장되고, 작업 ID별 멱등 처리/임대/갱신/만료 복구,
실패 재시도를 지원합니다. 외부 호출 결과가 불명확하면 유료 호출은 재시도하지
않습니다. 큐의 job/result는 AES-256-GCM 인증 암호화를 사용합니다.
작업자 heartbeat는 최근 작업자 동작만 나타내며 전원이 켜져 있는지 직접
보증하지 않습니다. 작업 스케줄러는 현재 로그인 사용자 권한에서 실행하고,
로그인 및 네트워크 환경에 따라 실제 시작 여부가 달라집니다.
제거 명령은 `Install-LumiWorker.ps1 -Remove`입니다.

## 4. 선택적 개인 HTTPS 릴레이

다른 장치에서도 작업을 등록하고 PC가 다시 연결되면 실행하게 하려면,
직접 관리하는 비공개 HTTPS 서버(또는 개인 VPN 내부)를 사용합니다.
GitHub 이슈·리포지토리를 작업 데이터 저장소로 사용하지 않습니다.
릴레이에는 각 역할의 별도 인증 토큰만 설정하며 암호화 키는 절대 주지 않습니다.
클라이언트/PC 작업자는 같은 암호화 키를 안전한 별도 경로로 공유해야 합니다.
예를 들어 릴레이 환경에 `LUMI_CLIENT_TOKEN`, `LUMI_WORKER_TOKEN`을
설정하고 다음처럼 시작합니다.

```sh
python lumi_runtime.py relay --host 127.0.0.1 --port 8765
# 원격 접속은 신뢰 가능한 TLS 인증서로만 허용
python lumi_runtime.py relay --host 0.0.0.0 --port 8765 --cert /secure/tls.crt --key /secure/tls.key
```

릴레이 배포, 방화벽/VPN, TLS 인증서, 인증 토큰 교환은 운영자가 관리합니다.
기본값은 루프백이며 외부 공개가 필요하지 않으면 그대로 두십시오.
TLS 검증은 비활성화하지 않습니다. 구성 파일의 `relay_url` 또는
`LUMI_RELAY_URL`에 HTTPS URL을 지정한 뒤 다음을 사용할 수 있습니다.

```powershell
python lumi_runtime.py submit --remote --kind doctor
python lumi_runtime.py worker --remote --once
python lumi_runtime.py status <job-id> --remote
python lumi_runtime.py health --remote
```

원격 읽기는 사전에 별칭마다 `allow_remote_read: true`를 명시한 경우에만
허용합니다. 원격 직접 질문도 `allow_remote_ask: true`가 필요합니다.
신뢰하지 않는 조직/공용 서버에서 사용하지 마십시오. 릴레이는 암호문·작업 ID·
상태·재시도/시간 메타데이터를 보유하며, 암호화가 트래픽 메타데이터까지 숨기지는
않습니다. 실제 운영 전에 서버 인증서, 역방향 연결, 방화벽 및 키 관리 검증을
수행하십시오. 실행 중 연결이 끊기면 임대 만료 이후 동일 로컬 읽기 작업을
재시도할 수 있습니다. `submit --id <job-id> --remote`는 로컬 암호화 outbox의
같은 요청을 재등록합니다.

## 5. 로컬 우선 라우터와 유료 API 예산

기본적으로 자동 유료 요청은 꺼져 있습니다. 기존 MCP 도구와 원격 작업자는
클라우드 API를 호출하지 않습니다. 사용자 PC의 CLI에서만 공개 텍스트를 직접
제공하고 승인했을 때 선택적 API 호출을 허용합니다. 토큰 예산은 UTC 일 단위,
SQLite 트랜잭션으로 예약하고 공급자의 실제 사용량으로 정산합니다.
텍스트 바이트 기반 예약치는 보수적 추정치입니다. 공급자 실제 사용량이 초과하면
초과분을 기록하고 이후 호출을 제한합니다. 네트워크 오류로 결과가 불명확하면
예약을 유지합니다. 공급자 사용 기록을 확인한 사용자만 수동 정산합니다.

```powershell
python lumi_runtime.py budget
# 명시적 사용 의사와 제공자 설정이 있을 때만 예산 설정
python lumi_runtime.py budget --set 20000
"Public example question" | python lumi_runtime.py dispatch
# 유료 호출을 명시적으로 허용할 경우에만 아래 옵션 사용
"Public example question" | python lumi_runtime.py dispatch --urgent --approve-cloud --public-text
python lumi_runtime.py reconcile <reservation-id> --actual <verified-actual-tokens>
```

`config.json`의 cloud를 활성화하고 명시적인 provider(openai/anthropic)와
실제 모델을 지정해야 합니다. API 키는 사용자 PC 환경 변수에만 설정하십시오.
이는 Claude/ChatGPT 구독과 별도인 API 비용입니다. API 어댑터는 고정 HTTPS
주소를 사용하고 리디렉션, 저장소 파일 자동 전송, 도구 실행을 허용하지 않습니다.
실제 유료 API 비교는 별도 비용이 발생하므로 기본 검증에서는 호출하지 않습니다.
원하는 경우 공개 합성 자료만 사용하는
`python lumi_runtime.py benchmark --paid --approve-cloud --public-text`를 실행할 수
있습니다. 5개 질문 각각 두 요청을 보내며, 매 요청은 별도로 예산을 검사합니다.
중간에 예산이 소진되면 중단됩니다.

## 6. GitHub 인수인계·MCP·원격 부팅

사용자 PC에서 `gh auth status`가 정상이라면 구성의 프로젝트 항목에
`github`(owner/repo), `handoff_issue`(기존 번호), `handoff_id`(정확한 ID)를
설정할 수 있습니다. `python lumi_runtime.py handoff <alias>`는 지정한 비공개
저장소와 이슈 제목/ID/열림/표식 및 main HEAD를 확인하고 읽기 전용으로
인수인계 원문을 반환합니다. 기존 GitHub 인수인계 자동화의 쓰기 규칙은 변경하지
않습니다. `github` 작업은 로컬 Git HEAD와 변경 여부, 선택적으로 열린 PR 수만
조회합니다.

MCP에 기존 local_ai_pack / local_ai_ask / local_ai_route 외에
local_ai_submit / local_ai_status / local_ai_metrics가 추가됩니다. 설정 후
기존 MCP 등록을 유지하고 세션을 다시 시작하면 사용 가능합니다.
원격 작업은 doctor, ask, pack, github, handoff만 허용합니다.

Wake-on-LAN은 사용자가 PC와 같은 네트워크에서 대상 MAC과 사설 LAN
브로드캐스트 주소를 설정해 활성화한 경우만 지원합니다. `wake`에 별칭별
enabled, mac, broadcast를 지정하고 `python lumi_runtime.py wake <alias>`를
실행합니다. BIOS/어댑터 전원 설정 및 LAN 연결은 별도 확인이 필요합니다.
매직 패킷 송신 성공이 PC 기동 성공을 보장하지 않습니다.

## 7. 검증 범위와 남은 운영 검증

로컬 회귀 테스트는 합성 데이터, 임시 SQLite, 실제 루프백 HTTP 요청, 모의
모델·모의 유료 API, 실제 임시 Git 저장소·Node/Python 테스트를 사용합니다.
개인 프로젝트 코드·비밀값·실제 원격 릴레이·유료 계정을 테스트에 사용하지
않습니다. 보안 검사는 코드와 회귀 테스트 범위이며 독립 침투 시험은 아닙니다.
실제 사용자 Windows/Ollama, 원격 TLS 배포, 실제 WOL 및 API 청구 데이터는
환경을 구성한 뒤 각각 검증해야 합니다.

## 로컬 협업 도구

`python lumi_dev.py tools`는 무료 로컬 도구의 설치 여부만 표시합니다.
Git과 SQLite를 기본으로 사용하고, ripgrep(`rg`)은 에이전트가 파일 위치를 알고 있을 때
빠르게 검색하는 용도입니다. Gitleaks와 Ruff는 사용자가 공식 출처에서 설치하면 별도
정적 검사에 활용할 수 있습니다. Lumi는 외부 도구나 액션을 자동 다운로드하지 않습니다.
도구가 없어도 기본 탐색과 테스트는 동작합니다.

```powershell
python lumi_dev.py --path C:/projects/example status
python lumi_dev.py --path C:/projects/example claim --agent codex --task issue-42 --scope src/core --minutes 60
python lumi_dev.py --path C:/projects/example release --token <claim-result-token>
```

로컬 임대는 동일 Git common directory를 공유하는 Worktree 간 경로 중첩을
트랜잭션으로 검사하며, `.`는 저장소 전체를 뜻합니다. 임대는 코드 수정 자체를
강제 차단하지 않는 협업 규약입니다. 토큰은 본인만 보관하고 작업 종료 시 해제합니다.
최대 4시간 후 자동 만료되므로 필요하면 새 임대를 얻기 전 작업 상태를 재확인합니다.
별도 클론·PC·클라우드 간에는 전파되지 않으며 GitHub 이슈 및 Draft PR의
소유권을 추가로 확인해야 합니다. 기존 프로젝트의 작업 잠금이나 배포 정책을 대체하지 않습니다.

공개 오픈소스 참고: [Git](https://github.com/git/git),
[ripgrep](https://github.com/BurntSushi/ripgrep),
[SQLite](https://sqlite.org/), [Gitleaks](https://github.com/gitleaks/gitleaks),
[Ruff](https://github.com/astral-sh/ruff).

### 모델을 사용하지 않는 빠른 식별자 검색

```powershell
python lumi_find.py --path C:/projects/example --term retry_save --limit 20
```

MCP의 `local_ai_find(term, path, profile, limit)`도 같은 기능을 제공합니다.
실제 함수·클래스·변수명을 알고 있다면 큰 문맥 팩이나 Ollama 대신 먼저 사용하세요.
설치된 오픈소스 ripgrep을 로컬에서 이용해 해당 문자열이 있는 파일만 고르고,
Python으로 다시 비밀값 여부와 일치 줄 번호를 확인합니다. 결과는 상대적 파일명과
줄 번호 최대 50개이며 원문을 내보내지 않습니다. ripgrep이 없거나 실패하면 동등한
Python 리터럴 검색으로 대체합니다. 구문 분석기가 아니므로 주석이나 테스트의
일치도 포함할 수 있고, 의미 검색은 기존 `local_ai_pack`을 사용합니다.

ripgrep 설치 및 공식 배포: https://github.com/BurntSushi/ripgrep/releases

## P1/P2: 개발환경 최적화 및 계측

### 코드 심볼, 변경 영향도, 공통 문맥 캐시

```powershell
python lumi_index.py --path C:/projects/example-web --term calculate_fare
python lumi_runtime.py test-plan web --base HEAD
python lumi_runtime.py project-test web --base HEAD --approve
python lumi_runtime.py project-test web --base HEAD --release --approve
```

`local_ai_symbols`는 Python AST와 JS/TS·C#·GDScript의 보수적 선언 탐색으로 파일명과
줄 번호, 확인 가능한 내부 참조를 반환합니다. SQLite에는 원문이 아니라 파싱한
메타데이터와 콘텐츠 해시만 저장합니다. 파일 내용을 다시 읽어 해시와 비밀값
검사를 거치므로 수정 시각이 유지되어도 변경을 감지합니다. C# 네임스페이스 등
정확히 해석하지 못하는 참조는 파일 의존관계로 단정하지 않습니다.

테스트 선별은 **사용자 설정에 등록된** Node.js 테스트와 확인된 정적 로컬 import
그래프에 한해 보수적으로 적용합니다. 삭제/미지원 파일, 동적 로드, 외부/별칭
의존성, 범위가 불명인 변경, 설정 파일 변경 또는 출시 게이트는 전체 실행합니다.
테스트 계획은 읽기 전용이고, 실행은 로컬에서 `--approve`를 준 경우에만 합니다.
Canon 검증과 Unity의 명시적 `dotnet_test_project`는 전체 검사를 사용합니다.
Unity EditMode/PlayMode와 실기기 게이트는 별도 유지합니다.
프로필의 선택 결과는 검증 보조이지 완전한 정적 분석/테스트 커버리지 보증이 아닙니다.

모델 요약 캐시는 Git common directory 기준으로 같은 저장소의 Worktree 간 공유하며,
질문·모델 태그·선택된 발췌와 전체 소스 해시로 검증합니다. 개인 Lumi home의
SQLite 파일에만 저장하고 프로젝트에는 별도 결과 팩만 남깁니다. 7일 만료,
256개/8MiB 제한, 원본 변경 시 무효화, 오류 시 정상 처리로 대체합니다.
같은 모델 태그를 새로운 가중치로 바꾸었다면 `--no-cache`로 다시 검증하세요.

### 로컬 비밀값 검사와 모델 라우팅

```powershell
python lumi_runtime.py security-scan web --base HEAD --require-gitleaks
python lumi_security.py --path C:/projects/example-web --base HEAD
```

Gitleaks는 공식 [GitHub releases](https://github.com/gitleaks/gitleaks/releases)에서
사용자가 확인해 설치한 실행 파일만 사용합니다. Lumi는 원격 다운로드·업로드 없이
변경된 텍스트를 로컬 stdin으로 전달하고 비밀값 자체나 외부 검사 로그를 출력하지 않습니다.
미설치, 검사 오류, 건너뛴 파일은 통과로 표시하지 않습니다. 내장 고신뢰 패턴은
추가 보호이며 전체 이력, 바이너리, 모든 자격증명 탐지까지 보장하지 않습니다.
`security-scan`/테스트 실행 결과에서 실패·불완전 상태는 적절한 종료 코드를 냅니다.

`local_ai_task_route`는 위치/심볼 검색, 테스트 계획, 보안 검사, 사용량 집계, 대시보드를
모델 없는 결정론적 도구로 추천합니다. 문맥은 로컬 모델 또는 발췌, 복잡한 추론은
승인과 예산을 만족한 경우에만 클라우드 경로를 제안합니다. 실제 실행/결제 권한은
기존 로컬 승인 경계를 그대로 따릅니다.

### CLI 실제 기록 비교 및 관제

새 세션에서 같은 과제를 기존 방식과 최적화 방식으로 각각 실행한 뒤,
명시적으로 고른 **별도** JSONL 로그만 비교합니다.

```powershell
python lumi_usage.py inspect --agent codex C:/example/rollout-before.jsonl
python lumi_usage.py compare --agent codex --before C:/example/rollout-before.jsonl --after C:/example/rollout-after.jsonl --same-task --save
python lumi_usage.py compare --agent claude --before C:/example/claude-before.jsonl --after C:/example/claude-after.jsonl --same-task --save
python lumi_runtime.py dashboard
```

Codex는 세션 누적 카운터를 중복 합산하지 않고, Claude는 동일 요청의 복수 콘텐츠
블록을 중복 합산하지 않습니다. 캐시 읽기/생성 및 출력 카운터를 별도 표시합니다.
지원되는 로그 레코드만 읽으며 프롬프트·응답·식별자는 저장하지 않습니다.
누락되거나 불완전한 기록은 정확한 A/B로 표시하지 않습니다. 세션 기록의 시각
범위는 작업 지연 시간이 아닙니다. 실제로 잰 두 작업 시간을 전달하려면
`--baseline-seconds`와 `--optimized-seconds`를 함께 사용합니다.
CLI 기록은 모델 카운터이며 ChatGPT/Claude 구독 할당량이나 실제 청구 금액이 아닙니다.

대시보드는 사용자 Lumi home의 `dashboard.html`에 저장됩니다. 30일 테스트/보안/인덱스
집계, 로컬 작업자 heartbeat, 명시적 유료 API 예산, 추정 문맥량, 로컬 Ollama 실측,
사용자 선택 CLI 세션 A/B를 분리해서 표시합니다.

### 사용자 PC 안전 업데이트 및 직접 검증

최신 GitHub의 최신 main 전체 SHA를 확인한 뒤, 이미 갱신한 로컬 Lumi 저장소의
깨끗한 main에서 다음을 실행합니다.

```powershell
python update_lumi_pc.py --expected-commit <reviewed-40-character-main-SHA>
```

업데이트 도구가 설치된 기존 체크아웃에서 `--update`를 추가하면 지정한
공개 Lumi 저장소 origin 확인, 깨끗한 main 확인, fetch 결과 SHA 대조,
fast-forward만 허용합니다. 기존 작업·브랜치·설정을 강제로 변경하지 않습니다.
필요한 경우만 `--install-dependencies`를 명시합니다.
검증은 회귀 테스트, 기존 MCP 등록, 초기화(기존 비밀 재생성 금지), Ollama 실제
`prompt_eval_count/eval_count` 및 정답률·경과 시간을 비교하는 합성 근거 과제,
대시보드 순으로 진행합니다. 두 비교군이 모든 과제에서 정답일 때 품질 게이트가
통과됩니다. 입력 토큰이 감소하지 않으면 절감 검증도 통과시키지 않습니다. 보고서에는 실제 Git 커밋·도구 설치 여부·계측 상태가 표시됩니다.
장치나 모델이 없으면 실제 측정을 성공으로 꾸미지 않습니다.

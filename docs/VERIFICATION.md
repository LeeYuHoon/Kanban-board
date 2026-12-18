# Kanban 검증 기록
## 2026-11-12 실사용 고도화: 종합 검수·실모델 전체 흐름·직군 분업 연결
**최신 기준 (이 절이 아래 누적 기록보다 우선한다).**
- 전체 단위 테스트 **280개 통과** (`python3 -m unittest discover -s tests`, 이전 부분집합과 합산하지 않음). 브라우저 시험 16종 순차 실행 통과: `workflow`·`quota_handoff`·`parallel_review`·`graph_proposal`(신규)·`workspace_ui`·`workspace_planning`·`collaboration`·`execution`·`policy`·`remote_execution`·`remote`·`collection`(20)·`grouping`(10)·`obsidian`(16)·`search`(12)·`responsive`.
- 시험 실행 방법: 브라우저 시험은 **동시에 여러 개를 띄우면 시간 초과로 실패**하므로 순서대로 실행한다. 사용 중인 Kanban 서버가 있으면 서버 잠금 때문에 수집 계열 시험이 시작되지 않으므로 `HOME=$(mktemp -d) node scripts/<이름>.cjs`로 격리한다. `responsive_smoke`는 `KANBAN_URL`로 격리 서버를 지정한다. `populated_smoke`는 임시 데이터와 자체 서버로 혼자 실행된다(2026-12-16).
- 오래된 시험 기대값 수정(기능 변경 반영): 자동 협업은 항상 준비 단계를 포함하므로 할당량 이관 실행 수 6→7(단계 구성까지 검증), 미리보기의 새 작업 시작 경로 `#stage/`→`#preparation/`, 연결 표시 `● Main 연결됨`, 제거된 `#new-card` 대신 `#add-project`.
- **결함 수정 (독립 코드 리뷰 후 코드로 재확인):**
  - 작업본 생성 전에 실패한 실행이 이전 작업본 연결(`parent`)을 덮어써, 재개 시 이전 구현이 사라지고 기준 커밋 변경 확인을 우회하던 문제. 성공했거나 작업본이 있는 실행만 연결한다. 회귀 시험은 수정을 되돌리면 실패함을 확인했다.
  - 자동 협업 폴링 스레드가 예외 처리 중 다시 예외가 나면 종료되어 모든 흐름이 실행 중으로 멈출 수 있던 문제, `stop_run`이 잠금 밖에서 상태를 읽던 경쟁 조건. 중단·서버 종료는 실행별로 실패를 격리한다.
  - AI 테스트 담당이 1명일 때 종료 코드만으로 다음 단계로 넘어가던 문제. 병렬 검토와 같은 JSON 판정을 요구하고 불승인·형식 오류는 수정 단계로 되돌린다.
  - 교차 검토 후 의견 불일치로 수정 단계를 재개할 때 검토 지적이 전달되지 않던 문제.
  - 시간 예산이 병렬 담당 수만큼 중복 합산되던 문제(실행 구간 합집합으로 계산).
  - 재개 시 담당 교체가 추가 담당(병렬 검토 인원)을 지우던 문제.
  - 검토 후 보류: 변경이 없는 반영은 상태 `applied`와 함께 “반영할 변경이 없습니다”를 기록한다(거짓 성공이 아니라 판단해 유지).
- **런처 결함:** 격리 시험용 런처(`KANBAN_LABEL` 지정)가 다른 체크아웃에서 실행 중인 **실제 사용자 서버까지 종료**하던 문제(`test_launcher` 실행 중 확인). 격리 인스턴스는 자기 체크아웃 또는 같은 HOME 서버 잠금을 가진 서버만 종료한다. 기본 설치의 기존 동작은 그대로다. 수정 후 전체 시험 동안 사용자 서버 PID 유지 확인.
- **실제 모델 전체 흐름 (`scripts/real_full_flow_check.py`, 임시 Git 저장소만 수정):** 로컬 Ollama `qwen3:4b`로 준비 → 직군 구성 → 설계 → **승인 전 원본·구현 실행 없음** 확인 → 승인 → 구현 → 검증 명령 → AI 테스트 → 검수 → diff(calc.py만) → 반영 → 원본 테스트 통과·테스트 파일 불변까지 완주.
  - 병렬 2+2명 실행 2회 중 1회 완주(`.local/real-full-flow-check-ollama-parallel.json`, 최대 동시 2). 첫 회는 테스트 담당 2의 실행 실패로 **성공 처리 없이 일시정지**했으며, 당시 진단 기록이 없어 원인은 미확인이다(이후 스크립트에 실패 출력 기록 추가).
  - 수정 후 코드로 단일 담당 실행 1회 완주(새 테스트 판정 경로 포함, `.local/real-full-flow-check-ollama.json`).
  - Claude·Codex CLI 설치 확인(2.1.322 / 0.167.0). 이번 세션에서는 과금 가능성이 있는 Claude·Codex 실모델 전체 흐름을 실행하지 않았다. 같은 스크립트를 `--tool claude|codex`로 실행할 수 있다.
- **직군별 실제 실행 연결 (신규):** 준비 단계 역할에 선택적 `files`(수정 범위)를 추가했다. `GET /api/execution/graph-proposal/<flow>`가 기존 `task_graph`로 분업안을 만든다. 범위가 겹치는 역할은 하나의 하위 작업으로 묶어 한 AI가 겸임하고, 의존성을 하위 작업 선행 관계로 옮긴다. 동시 실행 수는 역할 수가 아니라 의존 그래프 폭으로 정한다(최대 4). 범위 미지정·단일 구현 역할·병합 후 순환이면 단일 흐름을 유지한다.
  - 실제 화면 작업 상세의 분업 패널에서 “AI 작업 준비 결과로 분업 제안 보기” → 설계 승인 전(계획 확인 단계)에만 “자동 협업을 종료하고 분업 계획 저장”. 저장은 실행을 시작하지 않으며 기존 분업 시작·하위 작업별 계획 승인·통합 검증·검수·반영 확인을 그대로 거친다. 이미 분업 계획이 있으면 저장을 막는다.
  - 검증: `tests/test_graph_proposal.py`(범위 검증·독립 병렬·겹침 병합·선행 직렬화·단일 흐름 판단), `scripts/graph_proposal_smoke.cjs`(실제 HTTP·브라우저, 3개 역할 → 3개 하위 작업, 동시 2, 실행 수 불변, 원본 불변, 390/768/1440px). 시험 대역 CLI 사용. **실모델이 `files`를 채운 분업 완주는 미검증.**
## 2026-11-12 직군별 도구 연결 보완
- 도구 요구사항에 선택적 `role_ids`를 추가했다. 해당 실행 단계에 참여하는 실제 직군만 지정할 수 있으며 잘못된 ID·중복·단계 불일치는 거부한다. 기존 데이터의 생략/빈 배열은 단계 공통으로 유지한다.
- 직군 카드의 예정 도구와 실행 기록을 함께 필터링한다. 동일 단계의 다른 직군에 지정 도구가 표시되지 않는지, 기존 단계 공통 도구는 함께 표시되는지 브라우저 DOM 검증을 통과했다.
- 도구 실행 자체는 기존 단계별 AI가 수행하므로 카드에는 ‘지정 직군 적용/단계 공통’과 ‘단계 실행 기록’을 표시한다. 직군별 별도 실행이나 격리로 표현하지 않는다.
## 2026-11-12 AI 도구 선정과 실행 기록
- 작업 준비 AI가 필요한 기능·담당 단계·선정 이유·필수 여부를 구조화한다. 설치 활성화, 실제 호스트 버전, 정확한 모델·권한 조합, 메타데이터·연결·대표 과제 검증을 통과한 후보만 자동 선정한다. 자동 설치·계정 연결·권한 확대는 하지 않는다.
- 작업별 기존 수동 도구 설정은 보존하며 자동 선정은 협업 흐름 전용 manifest로 고정한다. 설계·구현·검토 실행에서 재검증 후 실제 지침/MCP 연결 설정에 전달한다. 서로 다른 모델의 병렬 검토 단계에는 공통 검증되지 않은 도구를 자동 배정하지 않는다.
- 도구가 없으면 기본 기능으로 대체 가능한 요구만 계속 진행한다. 필수 요구는 준비 결과와 사유를 저장하고 일시정지하며, 재개 시 다시 분석한다. 이전 준비 결과는 최대 8회 보존한다.
- 결과는 실행 배정, 스킬·문서형 플러그인 지침 전달, MCP 실행 전달(호출 미확인), 구조화된 MCP 호출 기록을 구분한다. 모델의 자연어 사용 주장은 호출 근거로 인정하지 않으며 호출 성공·품질을 추정하지 않는다.
- 관련 **46개 테스트 통과**: 검증되지 않은 도구·권한 확대·선정 후 비활성화 차단, 수동 설정 보존, 단계별 실제 전달, 사용 보고, JSON 구조 검증, 병렬 검토·기존 MCP·플러그인 회귀 포함.
- 실제 HTTP/브라우저 `workflow_smoke.cjs`: 준비에서 선정된 스킬 표시 → 계획 승인 → 검수 실행 → 지침 전달 확인, 새로고침·반영·390/768/1440px 확인. CLI는 격리된 시험 대역이다. 설명용 미리보기 도구 패널도 같은 3개 폭에서 오류·넘침 없음.
- 실제 Ollama `qwen3:4b`는 추가 도구가 필요 없는 과제를 `tools: []`로 구성하고 설계·승인 대기까지 완료했다. 원본 불변. 증빙 `.local/real-preparation-tools-check.json`. 이번 실행은 외부 MCP 자동 선택의 실모델 검증은 아니다.
## 2026-11-12 AI 작업 준비 연결
- 실제 로컬 Ollama `qwen3:4b`: 프로젝트 파일 읽기 → 구조화된 역할 구성 생성·검증 → 설계 자동 실행 → 계획 승인 대기 도달, 원본 불변 확인. `scripts/real_preparation_check.py`, 증빙 `.local/real-preparation-check.json`.
- 신규 실제 UI의 자동 협업 시작 요청에 `preparation=true`를 포함한다. 별도 작업본의 읽기 전용 설계 AI가 프로젝트 근거·필요 직군·선정 이유·목표·범위·결과물·완료 조건·의존성을 생성한다. 검증한 결과를 저장하고 설계로 자동 전달하며 기존 계획 승인과 반영 승인을 유지한다.
- 기본 단계별 모델을 그대로 배정한다. 전문 역할별 별도 에이전트나 동적 병렬 스케줄러는 추가하지 않았다. 이전 API 호출과 진행 중인 기존 흐름은 기존 동작을 유지한다.
- 구조 오류, 중복 ID, 없는 선행 역할, 순환 의존성, 검증 담당 누락은 설계 전에 중단한다. 중단·담당 변경·재개·새로고침을 기존 흐름으로 처리한다.
- 준비/자동 협업/병렬 검토/원격 실행 관련 32개 테스트 통과. 실제 HTTP 서버 기반 `workflow_smoke.cjs`에서 준비 결과 표시, 설계 승인 전 무수정, 최종 반영, 390/768/1440px 반응형 통과.


## 2026-11-12 N명 테스트 분석·검수

- 테스트·검수 각각 1~4명: 기본 팀/작업 설정의 도구·모델·노력 개별 저장, 단일 담당 호환, 추가·제거·상한·새로고침 복원 UI 확인. 화면 예시와 실데이터 화면 모두 갱신했다.
- 동일 부모 작업본과 해시에서 읽기 전용으로 병렬 실행한다. 공유 읽기 잠금은 저장된 검토 그룹의 실행 ID·담당·부모가 일치하는 경우에만 허용한다. 구현·검증 명령과 직접 실행의 배타 잠금은 유지한다.
- 독립 결과 통합·중복 지적의 근거 보존·고위험 지적의 승인 차단·1회 교차 검토·미해결 불일치 일시정지. 한쪽 실패·취소·예산 소진·코드 변경·잘못된 결과 형식은 완료가 아니다.
- 실제 Claude·Codex: 테스트 분석과 검수 각각 2명 동시 실행, 두 단계 모두 통과, 동시 실행 최대 2, 임시 원본 불변. `scripts/real_parallel_review_check.py`, 증빙 `.local/real-parallel-review-check.json`.
- 전체 **260개 테스트 통과** (129.725초). 그룹 동시 실행, 한 슬롯 대기, 전체 중단, 재시작 후 미재실행, 의견 충돌의 제한, 코드 변경 무효화, 실패한 담당, 예산 제한을 포함한다.
- `parallel_review_smoke.cjs`, `collaboration_smoke.cjs`, `workflow_smoke.cjs`, `workspace_ui_smoke.cjs` 통과. 기본 팀 저장·반응형·기존 단일 담당 흐름을 확인했다. 기존 collaboration 브라우저 시험의 서버 구성에 실행 관리자가 빠져 발생한 404도 시험 구성에서 수정했다.
- 범위: AI 테스트 분석의 병렬화이며 실제 테스트 명령의 무조건 병렬 실행이나 테스트 파일 자동 작성은 아니다. 실물 원격 다중 검토는 미검증이다. 기본 동시 실행 한도는 사용자 설정 그대로 유지한다.

## 2026-11-12 추가 어댑터 실제 검증

- MCP: 실제 Ollama qwen3:4b, Codex, Claude 모두 서버에만 존재하는 무작위 값을 호출해 반환했다. 호출 이벤트와 최종 답변을 함께 확인했다. 재현: `python3 scripts/real_mcp_check.py`, 증빙 `.local/real-mcp-check.json`.
- 선택한 버전의 해시를 재검증하고 개별 stdio 서버를 파일/네트워크 샌드박스로 실행한다. 프로젝트 읽기·쓰기 외 권한은 거부하고 환경 자격증명을 전달하지 않는다. 종료·중단 때 서버 프로세스 그룹도 정리한다.
- Codex는 선택한 서버의 시작을 필수로 지정하고 그 서버에만 사전 승인 설정을 전달한다. Claude는 restricted·명시 MCP 설정·훅 차단·규칙 자동 로딩 제외를 유지한다. 참고: [OpenAI 공식 MCP 설정](https://learn.chatgpt.com/docs/extend/mcp?surface=cli), [Claude 규칙 제외 설정](https://code.claude.com/docs/en/memory).
- 플러그인: Claude 문서형 플러그인의 manifest 이름/버전과 지침 파일을 검증해 선택된 작업에만 전달했다. 실제 모델의 무작위 표식 응답과 원본 불변 통과. 재현: `python3 scripts/real_plugin_check.py`, 증빙 `.local/real-plugin-check.json`. 네이티브 플러그인 실행이나 훅 지원으로 확대 해석하지 않는다.
- Gradle: 로컬 Unix Docker 엔드포인트·설치된 이미지 ID를 고정한다. 네트워크 없음·읽기 전용 루트·권한 제거·리소스 한도, 작업본과 읽기 전용 배포본만 마운트한다. 실제 실패→통과와 중단 정리를 검증했다.
- 현재 DB의 원격 장치 목록은 비어 있다. 실물 원격 검증은 미실시이며, 기존 분리 DB·RPC·권한 회수·멱등성 시험 결과와 구분한다.

## 2026-11-12 P5–P8 확장 및 실제 Ollama 검증

- 최종 검증: 전체 **250개 테스트 통과**(119.140초). 이후 MCP serverInfo 누락 회귀 1개를 추가하고 MCP 관련 8개 테스트 재검증 통과. 실행·자동 협업·원격·할당량 인계 브라우저 회귀 통과. 확장 화면은 분석 응답을 16초 지연시켜도 완료되는지 포함해 검증했다. 모델 분석·소스 다운로드·두 시험 준비에는 작업에 맞는 요청 제한 시간을 적용했다.

- Ollama 0.40.16 서버 확인 후 설치된 모델이 없어 `qwen3:4b`를 내려받았다. 실제 로컬 계획·파일 읽기/쓰기·독립 검수, 규칙 표식·동일 해시·원본 불변을 확인했다. 재현: `python3 scripts/real_ollama_check.py`, 증빙 `.local/real-ollama-check.json`. 앱 모델 카탈로그에서 보고하는 추론 설정을 사용한다.
- P6: 실제 GitHub `ollama/ollama` 릴리스 수집 → 로컬 모델 적합성 분석 → 캐시 재사용 통과. 큰 릴리스 응답은 20개씩 최대 5페이지로 나누어 조회한다. 재현: `python3 scripts/real_discovery_check.py`, 증빙 `.local/real-discovery-check.json`.
- 정기 분석은 별도 옵트인이다. 키워드가 맞는 최대 3후보, 회당 토큰 한도, UTC 일일 예산을 먼저 예약한다. 미측정·중단 사용량은 예약분을 유지하며 재시작으로 예산이 초기화되지 않는다. 정기 수집과 수동 분석의 호출은 구분한다.
- 후보 소스는 GitHub 태그의 검토용 ZIP으로만 내려받는다. 해시·파일 목록·라이선스 파일·스킬 미리보기를 표시하며 설치/실행하지 않는다. 경로 탈출·심볼릭 링크·중복 경로·시크릿·압축 크기 초과 시험 통과. 실제 배포본 다운로드의 신뢰성을 보증하는 기능은 아니다.
- P7: 두 버전의 동일 기준점·목표·규칙·역할 시험 작업을 자동 준비하고 완료 결과를 비교한다. 실제 Claude/Codex 두 시험 완료, 비교 통과, 승격과 이전 버전 복구, 원본 불변 확인. 재현: `python3 scripts/real_trial_check.py`, 증빙 `.local/real-trial-check.json`. 이 명령은 계정 사용량을 소비한다.
- P8: 실제 Claude/Codex 분업에서 `20+21` 통합 실패 → B 재할당 → `20+22` 재검증 → 독립 리뷰 → 임시 원본 반영 성공. 재현: `python3 scripts/real_graph_check.py`, 증빙 `.local/real-graph-check.json`.
- 원격 분업은 기존 실행 grant·RPC를 사용한다. 동일 Git 커밋의 격리 작업본, 선행 변경 전달, 정책 고정, 검수 후 patch 해시 확인, Main 통합, 원격 원본 불변을 시험했다. 반복 준비의 멱등성과 권한 회수도 검증했다. `tests/test_remote_graph.py`는 분리 DB·서비스·전송 계층과 모의 AI CLI를 사용하며 실물 두 컴퓨터 시험은 아니다.
- 검수 완료한 하위 작업이 바뀌면 통합을 거부한다. 원격 연결이 끊긴 상태의 중단 요청은 남겨 재전송하며, 확인되지 않은 중단이 있으면 재개하지 않는다. 하위 작업별 구현 담당을 지정할 수 있다.
- 초기 Gradle 시험은 macOS 네트워크 차단과 내부 소켓 충돌로 실패했다. 이후 Docker network=none 실행부를 구현해 동일 Gradle 9.7.1의 의도된 실패→수정→통과, 외부 연결·호스트 홈·자격증명 차단, 중단 시 컨테이너 삭제까지 통과했다. 재현: `python3 scripts/real_gradle_check.py`, 증빙 `.local/real-gradle-check.json`. 이미지와 배포본은 사전 설치가 필요하며 자동 다운로드하지 않는다.
- 브라우저에서 정기 분석 켜기/끄기·후보 분석·검토본 다운로드·두 시험 준비와 기존 5개 화면/5개 해상도를 확인했다. 할당량 인계 시험의 설정 저장 확인은 DOM 값 대신 HTTP 완료를 기다리도록 보완했다.
- 프로토콜 근거: [Ollama Chat API](https://github.com/ollama/ollama/blob/main/docs/api.md), [Gradle의 오프라인 소켓 제약](https://github.com/gradle/gradle/issues/25762).

이 절과 위 최신 어댑터 검증이 아래 초기 기록보다 우선한다. 실물 원격 컴퓨터는 등록된 장치가 없어 미실시다. 실행 훅 플러그인·원격 추가 도구·네트워크 인증 MCP는 지원 범위에서 제외한다.

## 2026-11-12 순차 보완 — P2·P3·P4

- 최종 전체 회귀: **227 tests, OK** (99.146초). 브라우저 정책/도구/탐색/터미널/분업 회귀와 승인본 다운로드 검증 통과. `git diff --check` 및 변경 JavaScript/Python 문법 검사 통과.

- P2: 승인된 규칙을 `commons.md`로 내려받는 버튼을 추가했다. 브라우저에서 내려받은 UTF-8 본문이 승인본과 정확히 같은지, 프로젝트 원본을 쓰지 않는지 확인했다.
- 규칙 가져오기는 URL 인코딩된 로컬 Markdown 참조를 처리하고 외부 URL은 제외한다. 읽기 자체를 크기 제한하며, 디렉터리·이름 있는 파이프 등 일반 파일이 아닌 경로는 가져오기를 막는다.
- P4: 기능별 추천 결과가 동일 담당에게 같은 도구의 서로 다른 버전을 전달하려 하면 실행 준비를 대기로 돌린다. 한 버전이 여러 필수 기능을 충족하면 본문은 한 번만 전달한다.
- 재현: `python3 -m unittest tests.test_policies tests.test_ollama_execution tests.test_task_routing tests.test_tool_registry tests.test_mcp_probe`, `node scripts/policy_smoke.cjs`.
- 실제 스킬 주입 검증 명령은 `python3 scripts/real_policy_check.py --with-skill`. 임시 번들에만 있는 무작위 표식을 Claude·Codex의 최종 응답에서 확인하고, 고정된 번들 해시 및 원본 불변을 검사한다. 실제 모델을 호출하므로 계정 사용량을 소비한다. 결과는 `.local/real-skill-check.json`에 기록한다.
- 실제 실행 결과: Claude 계획·Codex 구현·Claude 검수 모두 성공. `skill_verified`, `content_valid`, `original_unchanged`, `same_policy_hash` 모두 true. 이 근거는 해당 문서형 스킬 시험에 한정하며 MCP/플러그인 지원으로 확대 해석하지 않는다.
- 현재 환경에는 Ollama 실행 파일과 11434 포트의 서버가 없어 실제 Ollama 검증은 수행하지 않았다.

## 2026-11-12 확장 구현 최종 검증

- Python 전체 회귀: `python3 -m unittest discover -s tests` — **222 tests, OK**.
- 실제 Claude 계획 → Codex 구현 → 의도된 검증 실패 → Codex 수정 → 프로그램 검증·AI 테스트 → Claude 독립 리뷰 → 임시 저장소 반영 성공. 승인 전 원본 불변, 모든 단계 동일 정책 해시 확인. `scripts/real_workflow_check.py`, `.local/real-workflow-check.json`.
- 별도 실제 정책 전달 시험: Claude 계획·Codex 구현·Claude 리뷰 성공, 동일 정책 해시와 원본 불변 확인. `scripts/real_policy_check.py`, `.local/real-policy-check.json`. 두 스크립트는 실제 모델을 호출하며 실행 비용이 발생한다.
- 브라우저 회귀: `policy_smoke.cjs`, `execution_smoke.cjs`, `workflow_smoke.cjs`, `remote_execution_smoke.cjs`, `quota_handoff_smoke.cjs` 통과. 실제 HTTP·Git·PTY·검증기와 모의 AI CLI를 사용한다.
- 확장 화면: 정책 승인/보존, 도구 등록/설치/해제, 탐색 중복 제거, 터미널 재연결, 분업 생성, 비교 화면. 1366×768·1440×900·1920×1080·2560×1440·390×844 검증. 증빙 `.local/expanded-ui-qa/`.
- 공통 규칙은 DB 정본과 작업별 불변 스냅샷으로 보존한다. 원격 전달도 시험했다. Ollama의 긴 프롬프트 무음 잘림을 제거했고 초과 입력은 명시적으로 실패한다.
- 도구 등록/호환성/역할별 구성, 옵트인 정기 메타데이터 탐색, 동일 조건 비교·승격·복구, Main 터미널, 하위 작업 통합 실패 후 재할당을 구현했다.
- 한계: 도구 자동 주입·승격은 Main 문서형 스킬 중심이다. MCP 초기화/목록 조회는 실제 모델 호출 검증이 아니다. 플러그인·소스 자동 설치, 후보 자동 다운로드/시험, 다중 컴퓨터 분업 배정은 남아 있다. 실제 Ollama·실물 원격 장치·Gradle 의존성 프로젝트는 미검증이다. Gradle 오프라인 옵션과 검증 실행 직렬화는 테스트했다.
- 프로토콜 근거: [MCP lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle), [공식 Registry API](https://github.com/modelcontextprotocol/registry/blob/main/docs/reference/api/official-registry-api.md), [GitHub Releases](https://docs.github.com/en/rest/releases/releases?apiVersion=latest).

## 완전 제거와 재설치 — 2026-10-15

- `bin/kanban uninstall`: 서버·로그인 자동 실행(LaunchAgent, Kanban이 만든 폴더 포함)·DB(앱 `.local/`, `KANBAN_DB` 외부 DB와 그 빈 폴더,
  자동 실행 설정에 저장된 `KANBAN_DB`까지)·연결된 Obsidian Vault의 `Kanban/`·앱 폴더·이 앱 경로의 시스템 Python 캐시 삭제.
  삭제 목록을 먼저 보여 주고 `삭제`/`delete` 입력 시에만 진행(`--yes`, `--keep-obsidian`). 앱 폴더는 임시 스크립트가 지우고 스스로 삭제.
  모든 삭제 경로에 `${VAR:?}` 보호.
- 격리 검증(가짜 HOME: 합성 Codex·Claude 로그, 사용자 노트가 있는 Vault, `~/Library` 없는 새 계정 / 별도 포트·launchd 라벨):
  설치·사용(Obsidian 노트·내 설명·백업·자동 실행) → 제거 → 외부 DB로 재설치 → 제거 → 확인 없는 제거 거부 → 제거.
  매번 **설치 전 파일·폴더 목록과 완전히 동일**(17개 항목), 사용자 파일 체크섬 동일, launchd 작업·포트·프로세스·/tmp 임시 파일 없음.
- `expect`로 실제 입력 확인: ‘아니요’ → 취소(아무것도 삭제 안 함), ‘삭제’(UTF-8) → 제거, ‘delete’(로캘 없음) → 제거.
- 발견·수정: 시스템 Python이 `~/Library/Caches/com.apple.python`에 바이트코드 캐시를 남김 → 실행기 전체에 `PYTHONDONTWRITEBYTECODE=1`
  (자동 실행 plist 포함). 첫 실행 시 로그 파일 없음 메시지. Playwright 설치가 `~/Library/Caches/ms-playwright`에 브라우저를 받던 안내
  → `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1`(시스템 Chrome 사용).
- 이 Mac의 실제 앱 폴더는 커밋되지 않은 작업과 실제 DB(카드 301개)가 있어 제거 테스트 대상에서 제외.
- 제거 후에도 남는 Kanban 외 항목: Codex·Claude Code 로그·설정, Vault의 다른 노트·`.obsidian`, 브라우저의 사이트 데이터(화면 설정).

## 다른 Mac 설치용 실행 파일·가이드 — 2026-10-15

- 추가: `bin/kanban`(start·stop·restart·status·open·logs·backup·doctor·install-login·uninstall-login·foreground), Finder 더블클릭용 `Kanban.command`,
  [README 설치·실행 안내](../README.md#빠른-시작). 서버는 SIGTERM을 받으면 Ctrl+C처럼 정상 종료(수집·Obsidian 스레드 정리).
- 점검: 코드에 사용자 전용 경로 없음(README의 예시 경로만 제거). 외부 패키지 없음.
  Python **3.9.6(시스템) · 3.11 · 3.12**에서 테스트 63개 통과(DeprecationWarning을 오류로 취급해도 통과). macOS 기본 bash 3.2 문법 확인.
- 새 Mac 모사: 저장소 사본(.local·.git 제외) + 가짜 HOME(합성 Codex·Claude 로그) + 최소 PATH(/usr/bin:/bin)로
  doctor → start(셸 종료 후에도 실행 유지) → 중복 start 방지 → status(카드 2개 자동 수집) → stop(정상 종료·포트 해제) 확인.
- `Kanban.command` 실행(브라우저 열기 요청 확인), 포트 충돌 안내, `KANBAN_PYTHON`으로 Python 3.12 실행, 실행 중 `backup` 일관성 확인.
- 로그인 자동 실행: 임시 라벨로 실제 LaunchAgent 등록 → 실행 확인 → 강제 종료 시 launchd 재시작 확인 → stop/uninstall 후 작업·파일·포트 정리 확인.
- 발견·수정: 최소 PATH에서 `lsof`(/usr/sbin)를 못 찾아 포트 충돌을 놓치던 문제, 실패 시 이전 로그까지 보여 주던 문제,
  launchd 해제가 비동기라 직후 상태가 틀리던 문제, 자동 실행 사용자의 재시작 방식(`restart` 추가), 종료 후 DB 복사 안내 → `backup` 명령으로 대체.
- 실제 서비스: `bin/kanban backup` 후 기존 4310 프로세스를 종료하고 `bin/kanban start`로 재시작, 카드 301개 유지 확인.
- 미검증: 다른 실제 Mac(새 계정·Intel)에서의 설치, Vault가 문서/iCloud에 있을 때 LaunchAgent의 macOS 파일 접근 권한.

## 웹의 ‘새 작업’ 기능 제거 — 2026-10-15

- 제거: 상단 ‘+ 새 작업’, 대기 칸의 ‘+ 작업 추가’, 작업 작성·수정 창, 상세의 ‘수정’·‘복제해서 새 작업’·‘터미널에서 시작하기’(명령 복사),
  `POST /api/cards`·카드 내용 수정 API, 상태 응답의 `run_command`. 웹에서는 카드 보관만 변경 가능.
- 보드는 진행 중 · 완료 · 확인 필요 3칸(남아 있는 대기 카드는 확인 필요에 표시, 실제 DB에는 0개). CLI(`kanban run`, `recover`, `board`)는 유지.
- Python 테스트 63개 통과(HTTP 테스트를 생성 404·수정 400·보관 200으로 변경). 브라우저 `collection_smoke` 20개(새 작업 UI 없음·3칸 확인 추가),
  `grouping_smoke` 10개, `obsidian_smoke` 16개, `search_smoke` 12개 통과.
- 실제 서비스(DB 백업 후 재시작)에서 새 작업 버튼 없음, `POST /api/cards` 404, 3칸 보드 확인.

## 메인 화면 검색(검색어·기간) — 2026-10-15

- 기존 ‘작업 검색’은 카드의 최신 요청·답변만 검색하던 한계를 확인 → 모든 프롬프트(1,412개, 2.8MB)를 서버에서 검색하도록 교체(`kanban/search.py`, `GET /api/search`).
- 시안(`.local/search-mock/index.html`) A+B 적용: 검색 패널(돋보기는 입력칸 오른쪽 끝), 대상·범위, 기간 칩·직접 지정, 요약·초기화, 카드/프롬프트 보기, 상세의 일치 프롬프트 펼침·하이라이트·‘일치만 보기’.
- 수정한 문제: 옛 검색칸 CSS(왼쪽 33px 여백)가 남아 글자와 아이콘이 겹치던 문제 제거. 입력 직후 이전 결과를 새 검색어와 함께 요약에 표시하던 문제 → 결과마다 검색 조건을 기록해 일치할 때까지 ‘검색 중…’ 표시.
- Python 테스트 **63개 통과**(검색 3개: 전체 이력·하위 세션·단어 AND·대상·와일드카드 이스케이프·기간·수동 카드·검증·특정 프롬프트 조회·API).
- 브라우저 `search_smoke` **12개**, `collection_smoke` 20개, `grouping_smoke` 10개, `obsidian_smoke` 16개 통과.
- 실제 서비스(DB 백업 후 재시작): ‘결제’ 카드 4개·프롬프트 9개, ‘Obsidian’+최근 7일, 기간만(오늘), 프롬프트 목록 날짜 그룹 확인. 응답은 디바운스 0.3초 제외 수십 ms.

## 칩별 내 설명 작성·수정·삭제 — 2026-10-15

- 새 테이블 `user_descriptions`(기록된 설명 `catalog`과 분리), `POST /api/descriptions`(빈칸 = 삭제, 2,000자 제한, Origin 검증).
- 마우스 올리기: 기록된 설명 + 내 설명, 없으면 ‘설명이 없습니다. 클릭해서 작성해 주세요.’ 클릭/Enter/Space: 창 고정 후 작성·수정, 취소.
- 수정한 버그: ‘설명 작성’ 클릭 시 버튼이 편집기로 교체되면서 바깥 클릭으로 오인되어 창이 닫히던 문제.
- Python 테스트 **60개 통과**(저장·수정·빈칸 삭제·검증·재시작 유지, API). 브라우저 `collection_smoke` **20개** 2회 연속 통과
  (작성 → 수정 → 빈칸 삭제, HTML이 텍스트로만 표시됨), `grouping_smoke` 10개, `obsidian_smoke` 16개 통과.
- 실제 서비스(DB 백업 후 재시작): 데스크톱·390px 모바일에서 안내 문구와 편집기 표시, 화면 안에 들어오는지 확인. 취소만 눌러 실제 DB에는 아무 설명도 저장하지 않음.

## 설명 창의 외부 디렉터리 검색 링크 — 2026-10-15

- 검색 URL을 실제로 확인한 사이트만 사용: AugmentClaude `/search?q=`(스킬·에이전트·MCP·플러그인 통합, `frontend-design` 결과 확인),
  Smithery `/search?q=`(MCP, `chrome` 117건 확인)와 `/skills?q=`(스킬, `frontend-design` 143건 확인; Smithery는 MCP·스킬 제공, 에이전트 없음). 검색 URL이 문서화·동작하지 않은 Skillselion, Claude Market은 제외.
- 프로젝트 전용 스킬을 catalog `skill_scope`로 구분(실제 27개). 이름 붙인 팀 에이전트, Codex 하위 에이전트, 내부 ID, 기본 에이전트 유형은 링크 없음.
- 설명 창은 마우스를 칩에서 창으로 옮겨도 유지되어 링크를 누를 수 있음. 스크롤 시 닫지 않고 위치를 따라감(칩이 사라지거나 화면 밖이면 닫음).
- Python 테스트 59개, 브라우저 `collection_smoke` 19개(링크 URL·새 탭·noreferrer·기본 유형 링크 없음·창 유지 확인), `grouping_smoke` 10개, `obsidian_smoke` 16개 통과.
- 실제 서비스(DB 백업 후 재시작)에서 플러그인 에이전트·MCP·스킬은 링크, `impl-photo`(general-purpose) 같은 팀 에이전트는 링크 없음 확인.

## 스킬 / MCP / 에이전트 설명 툴팁 — 2026-10-15

- 설명 출처: Claude 로그의 `skill_listing`·`agent_listing_delta`·`mcp_instructions_delta`·`deferred_tools_delta`,
  설치된 `SKILL.md` frontmatter(프로젝트·홈·Codex 시스템·플러그인 경로). 새 `catalog` 테이블과 `/api/catalog`, 한 번의 백필.
- Claude가 내부 ID(`a0233…`)로 보낸 SendMessage 수신자를 `Agent` 호출 결과의 agentId로 이름/유형에 연결(파서 v5, 전체 재수집).
- 실제 데이터 적용 결과: 스킬 24/27(없음: `example`, `review`는 파일 없음, `orca-emulator`는 CLI 제공),
  Claude 에이전트 이름 94개 전부 설명 연결(직접 10, 유형 경유 84), MCP 도구 15/18, Codex 하위 에이전트 5개는 ‘암호화되어 표시 불가’ 안내.
- Python 테스트 **59개 통과**(catalog 3개, ID→이름 연결 1개 추가). 브라우저 `collection_smoke` **19개**(호버·포커스·탭 툴팁 추가) 3회 연속 통과,
  `grouping_smoke` 10개, `obsidian_smoke` 16개 통과.
- 수정한 테스트 경쟁 조건: 보관 직후 대화상자가 보드 갱신보다 먼저 닫혀 카드 수를 세던 단계가 간헐 실패 → 보드 갱신을 기다리도록 변경.
- 테스트 중 발견해 수정: 칩에 `data-provider`를 쓰면 도구 필터 탭 선택자와 충돌 → `data-owner`로 변경.
- 실제 서비스(4310, DB 백업 후 재시작)에서 Claude 카드의 하위 에이전트 칩에 마우스를 올려 유형과 설명이 표시되는 것을 확인.

## 스킬 / MCP / 에이전트 수집 점검 — 2026-10-15

실제 로그 301개(Codex 297, Claude 4)의 레코드 유형과 도구 호출을 전수 집계해 저장된 사용 내역과 대조했다.

- 화면의 예시 프롬프트(Codex, 중단): 시작 직후 `turn_aborted`. 그 사이 명령 3개는 이전 요청의 백그라운드 프로세스 종료
  기록(`unified_exec_startup`, failed)이라 이 요청의 사용이 아님 → ‘확인된 기록 없음’이 맞음.
- 실제로 없음: Codex MCP 호출 0건(내장 `clock`·`web`·`image_gen`만 존재), Codex 스킬 호출 도구 없음(`AGENTS.md`의 스킬 목록 290건은 사용 아님),
  Claude 스킬 호출 4건·슬래시 명령은 `/model` 등만 존재.
- 누락이었음(수정):
  - Codex `exec` 스크립트 안의 도구(`exec_command`, `apply_patch`, `view_image`, `write_stdin` 등)가 `exec` 하나로만 기록됨.
  - Codex 하위 에이전트에게 보낸 `send_message`·`followup_task`, `SubAgentActivity`가 에이전트로 기록되지 않음.
  - Claude `SendMessage` 수신자(실행 중인 팀 에이전트)가 기록되지 않음.
  - 구버전 수집 기록은 7일 창 밖 파일과 8MB 넘는 파일을 끝까지 다시 읽지 못함 → 알려진 파일은 끝까지 이어 읽도록 수정.
- 실제 DB 백업 후 재수집 결과(요청 수 변동 없음, 카드·보관·묶기 변경 0, 요청 삭제 0):
  Codex 에이전트 있는 요청 3 → 12, `exec`만 기록된 항목 442 → 4. Claude 에이전트 있는 요청 98 → 404.
- Python 테스트 **55개 통과**(신규 4개: 코드 모드 도구·하위 에이전트 메시지, Claude SendMessage, 파서 업그레이드 재수집, 큰 오래된 파일 이어 읽기).
  브라우저 `collection_smoke` 18개(4회 중 1회 타이밍 실패 후 재실행 통과), `grouping_smoke` 10개, `obsidian_smoke` 16개 통과.

## Obsidian 패널을 왼쪽 메뉴로 이동 — 2026-10-15

- 본문 상단의 Obsidian 패널을 왼쪽 메뉴 하단 OBSIDIAN 블록(상태 점·한 줄 상태·짧은 설명·연동 설정/지금 동기화)으로 이동.
  긴 설명·오류는 줄임 표시하고 마우스를 올리면 전체 문구, 상세는 연동 설정 창에서 확인. 모바일은 상단 메뉴 아래 한 줄.
- 낮은 화면(높이 820px 이하)에서는 고정 문구를 숨겨 프로젝트 목록 공간을 확보.
- 브라우저 `obsidian_smoke` 16개, `grouping_smoke` 10개, `collection_smoke` 18개 통과. 실제 서비스에서 데스크톱(1512×693)과
  390px 모바일 화면 확인, 가로 넘침 없음.

## 프로젝트별 Obsidian 연동과 자동 저장 / 선택 저장 — 2026-10-15

- 전역 Vault·자동 동기화 토글을 프로젝트별 설정(연동 안 함 / 자동 저장 / 선택 저장, 프로젝트별 Vault·상태·오류)으로 교체.
  새 테이블 `obsidian_projects`, `obsidian_picks`만 추가했고 기존 테이블·노트 기록은 유지.
- Python 테스트 **51개 통과**: 프로젝트별 Vault·모드·상태 독립, 선택 저장의 선택 프롬프트만 기록(원래 번호 유지)·추가 선택 반영·
  해제 시 노트 유지, 한 프로젝트 Vault 장애가 다른 프로젝트에 영향 없음, 선택 검증, 선택 프롬프트가 실행한 하위 세션만 포함.
- 브라우저: `obsidian_smoke.cjs` **16개**(프로젝트 행별 잘못된 경로 오류, 자동 저장, 두 번째 프로젝트 선택 저장, 프롬프트 선택→노트 생성,
  자동 저장 무클릭 반영, 재시작 유지, 프로젝트별 실패 표시·재시도, 편집 충돌·복원, 연동 끄기 후 노트 유지, 선택 해제 후 노트 유지, 모바일),
  `grouping_smoke.cjs` **10개**, `collection_smoke.cjs` **18개** 통과.
- 실제 서비스(4310): DB 백업 후 재시작. 모든 프로젝트가 ‘연동 안 함’ 상태로 시작하며 실제 Vault에는 아무것도 쓰지 않음.
  이전 Vault(`LLM-obsidian/kanban`)는 입력란에 미리 채워짐. 기존 노트 10개는 그대로.

## 에이전트 자동 실행 세션 묶기와 프롬프트 접기 — 2026-10-15

- 실제 데이터 분석: 세션 카드 287개 중 277개가 `codex exec` 자동 실행(worktree 261개). 같은 저장소에서 진행 중이던
  대화형 프롬프트를 찾는 방식으로 실제 DB 사본에서 **278/278 연결**, 재실행 시 추가 연결 0(멱등). 연결된 부모 프롬프트는 모두 셸 명령 사용.
- Python 테스트 **48개 통과**(신규 `tests/test_linking.py` 7개: 저장소 식별, codex exec·Claude SDK 연결, 모호·미연결 유지,
  셸 사용 우선·중첩 실행, 하위 폴더 `cd` 시 프로젝트 유지와 프로젝트 출처, Obsidian 상위 노트 포함·기존 노트 이동·편집본 유지·빈 폴더 정리).
- 브라우저: `grouping_smoke.cjs` **10개**, `obsidian_smoke.cjs` **15개**, `collection_smoke.cjs` **18개** 통과.
  실행 중인 하위 세션이 갱신돼도 펼친 프롬프트와 하위 세션 목록이 유지되는지 포함.
- 실제 서비스(4310, DB 백업 후 재시작): 카드 290개 중 280개 연결, 보드 표시 10개, 사이드바 프로젝트 144개 → 4개.
  실제 Chrome에서 120개 프롬프트 카드가 접힌 상태로 열리고 프롬프트별 하위 세션 수 표시, 펼침 유지 확인.
- 실제 Vault(`LLM-obsidian/kanban`)에서 웹의 ‘지금 동기화’ 실행: 표시 노트 283개 → 10개, 미편집 노트 273개를
  `Kanban/.kanban-merged/`로 이동(삭제 0, 편집본 0), 빈 프로젝트 폴더 75개 제거, 오류 0. 기존 `환영합니다!.md` 해시 동일.
  Obsidian 앱에서 Kanban 아래 4개 프로젝트 폴더와 상위 노트(프롬프트 120개, 속성 22개) 표시 확인.

## Obsidian 단방향 내보내기 — 2026-10-14

작업 전 상태를 다시 확인했다: Python 테스트 23개 통과, 4310 서버는 9월 26일 코드로 실행 중이었다.

- Python 테스트 **41개 통과** (기존 23개 + Obsidian 18개, `python3 -m unittest discover -s tests`).
  - 네이티브 Codex·Claude Code 로그 → 수집 → 내보내기, 같은 세션의 요청·답변 순서 연결
  - 45개 요청 전체 이력(API 첫 페이지 30개와 대조), 재동기화·동기화 기록 유실·재시작 후 중복 없음
  - 진행 중 → 완료 답변과 새 요청이 같은 노트에 반영, 설정·자동 동기화·마지막 결과의 재시작 유지, 구형 DB 마이그레이션
  - 한글·이모지·중첩 코드 펜스·`---`·YAML/Markdown/HTML 특수문자·CRLF·U+2028·100,000자 답변의 원문 보존
  - 잘못된 Vault 경로 10종 거부, 폴더 쓰기 실패·Vault 소실 시 오류 기록과 수집 지속, 권한 복구 후 재시도 성공
  - 사용자 편집·속성 삭제 시 원본 보존과 최신본 사본, 복원 시 편집본 백업, 사용자 파일·심볼릭 링크 우회
  - 보관·카드 삭제·연동 해제 후 노트 유지, 4개 동기화기 × 3 동시 실행에서 중복·임시 파일 없음, 이동한 노트 추적
  - 자동 동기화 스레드: 기본 꺼짐, 켜면 반영, 끄면 중단. HTTP API 입력 검증과 Origin 차단
  - 원시 도구 인자(URL·프롬프트)와 thinking 내용이 노트에 없는지 확인
- `node scripts/obsidian_smoke.cjs`: 실제 Chrome에서 버튼을 눌러 **15개 시나리오 통과**.
  미설정 안내 → 잘못된 경로 3종 오류 → 저장 → 지금 동기화 → 카드의 Obsidian 열기 링크 → 자동 동기화 켜기와 새 요청 반영 →
  서버 재시작 후 유지 → 쓰기 실패 표시(수집 계속) → 권한 복구 후 재시도 → 편집 충돌 표시와 복원 → 연동 해제 후 노트 유지 →
  기존 필터·상세 → 390px 모바일 → JavaScript 오류 없음.
- 기존 `node scripts/collection_smoke.cjs` **18개 통과**.
- 실제 DB 백업본 복사본 → 임시 Vault 전체 내보내기: 카드 283개 = 노트 283개, 노트별 요청 수 불일치 0,
  가장 큰 세션 508개 요청(1.9MB 노트) 포함. 첫 동기화 1.2초, 재동기화 0.02초(변경 없음 283). 복사본은 확인 후 삭제.
- 4310 서버는 `.local/backups/`에 DB를 백업한 뒤 해당 PID만 종료하고 새 코드로 재시작했다(`.local/server.log`).
  카드 283개 유지, 수집 정상, Obsidian은 미설정 상태. `node scripts/live_collection_check.cjs` 읽기 전용 검증 통과, 브라우저 오류 없음.
- 증빙: `.local/obsidian-qa/report.json`, `synced.png`, `error.png`, `conflict.png`, `detail.png`, `desktop.png`, `mobile.png`,
  `settings-mobile.png`, `sample-note.md`.

### 실제 Vault 연결 (사용자 지정: `/Users/leeyuhun/LLM-obsidian/kanban`)

- 실제 Chrome에서 4310 웹의 Vault 설정 → 저장 → 지금 동기화를 눌러 노트 283개 생성(오류·충돌 0).
- Vault의 기존 `환영합니다!.md`는 동기화 전후 SHA-256 동일. 추가된 항목은 `Kanban/` 폴더뿐.
- 카드 상세에 Obsidian 열기 링크와 노트 경로 표시 확인. 같은 `obsidian://open?path=` URL로 Obsidian 1.13.7이
  kanban Vault에서 해당 노트를 열었고, 속성 20개(체크박스·숫자 포함)와 제목·본문·코드 블록 렌더링을 화면으로 확인.
  Chrome의 외부 앱 열기 확인창은 자동화가 응답할 수 없어 링크 클릭 대신 동일 URL을 macOS `open`으로 실행했다.
- 보기만 한 뒤 283개 노트 모두 해시 일치(미편집). 자동 동기화는 꺼진 상태로 두었다.
- 확장 프로그램이 연 탭은 `Sec-Fetch-Site: cross-site`로 요청해 기존 보호 로직이 첫 화면까지 403으로 막았다.
  최상위 문서 이동(`/`)만 허용하고 모든 API·정적 하위 리소스·POST는 계속 차단하도록 고치고 테스트를 추가했다.
- 참고: Obsidian은 `kanban_id` 값(`codex:…`, `claude:…`)을 URI처럼 링크로 표시한다. 동작에는 영향이 없다.

## 동일 세션 요청·답변 보존 수정 — 2026-09-26

- 수정 전 재현: 같은 세션에 question-1/answer-1 → question-2/answer-2 입력 시 카드 하나의 내용만 교체되고 이전 이력은 없음.
- 세션 카드는 유지하면서 `session_turns`에 요청별 상태·질문·답변·사용량·시각을 별도 저장하도록 수정.
- 구형 수집 커서는 원본 로그 처음부터 재해석해 이력을 복구. 카드 ID와 보관 상태 유지.
- Python 테스트 **21개 통과**, 실제 Chrome 브라우저 시나리오 **13개 통과**.
- Codex: 두 번째 요청 후 보관된 카드에서 첫 질문·답변을 펼쳐 실제 텍스트 확인.
- Claude: 두 번째 응답이 도착하는 동안 첫 질문·답변을 펼친 상태 유지, 두 응답 내용 각각 확인.
- 동일 문구의 반복 질문, 서버 재시작, 기존 커서 이전, 35건 페이지 조회와 새 요청 도착 후 다음 페이지 검증.
- 실제 DB의 별도 사본에서 원본 로그 재수집: 이 대화의 요청 6개와 완료된 답변 5개 복구 확인(현재 요청은 진행 중).
- `.local/collection-qa/conversation-history.png`에 합성 대화의 화면 검증 저장.
- 테스트는 합성 로그와 실제 기존 로그의 읽기 전용 검증으로 수행했으며, 테스트용 모델 호출은 추가하지 않음.

## 자동 수집 추가 검증 — 2026-09-26

- Python 테스트 총 **18개 통과**: 기존 기능 9개 + 네이티브 수집 9개.
- `node scripts/collection_smoke.cjs`: 실제 Chrome 브라우저 검증 **11개 통과**.
- UI 등록 없이 로그 파일만 생성해 프로젝트와 카드 자동 등록 확인.
- 열린 상세 화면에서 완료 반영, 같은 세션 재개, 보관 상태 유지 확인.
- 일시정지 상태로 서버 재시작 후 설정 유지, 재개 시 누락분 수집 확인.
- 반복 스캔·서버 재시작의 중복 방지, 필터·보관함·모바일 가이드 확인.
- 부분 JSONL, 깨진 행, 오래된 이벤트 재생, 파일 교체, 하위 에이전트 제외 검증.
- 기존 로컬 로그를 읽어 실제 Codex 3개 / Claude Code 2개 세션 수집 확인.
- 원본 로그·CLI 설정·기존 프로젝트는 변경하지 않았다. 실제 모델 호출은 추가하지 않았다.
- 실제 DB 백업 후 기본 서버(4310)에 자동 수집 적용. 기존 프로젝트 등록 유지.
- `.local/collection-qa/report.json`, `desktop.png`, `mobile.png`에 합성 로그 기반 검증 증빙 저장.

아래는 자동 수집 도입 전 수동 카드 UI의 검증 기록이다.

검증일: 2026-09-25 (KST)

## 범위와 결과

- Python 단위·HTTP·CLI 통합 테스트 **9개 통과**.
- Orca 실제 브라우저 클릭 시나리오 **38개 통과**.
- 별도 Chrome 프로필에서 반응형·연결 복구 시나리오 **8개 통과**.
- 실행 명령과 결과의 실제 클립보드 내용 일치 확인.
- 모바일 390px에서 작업 작성·도구 선택·수정 진입·취소 확인.
- QA 서버 종료·재시작 후 프로젝트 2개, 카드 3개, 상태·결과·사용량 유지 확인.
- JavaScript 구문 검사, `git diff --check` 통과.

실제 모델 호출은 하지 않았다. Codex·Claude 실행 결과는 가짜 CLI로 검증했으며,
브라우저의 완료·실패·중단 표시는 전용 QA DB의 명시적 테스트 데이터로 검증했다.
실제 설치된 CLI의 인증·모델 응답·권한 승인 흐름은 검증 범위에 포함되지 않는다.

## 실제 클릭한 흐름

1. 프로젝트가 없는 상태의 새 작업, 첫 프로젝트 추가, 취소, 닫기.
2. 존재하지 않는 폴더 거부, 정상 등록, 중복 폴더 거부, 두 번째 프로젝트 등록.
3. Claude Code / Codex 선택, 빈 제목 거부, 작업 생성, 실행 명령 복사.
4. 대기 카드 제목·도구 수정, 복제하여 새 작업 만들기.
5. 두 도구 필터, 전체 도구, 검색 결과 없음, 필터 초기화, 제목 검색.
6. 보관, 보관함 조회, 보관 해제. 보관 카드의 편집·실행 안내 숨김.
7. 개별 프로젝트 보기와 전체 보기. HTML 입력이 실행되지 않고 텍스트로 표시됨.
8. 진행 중 카드 조회, 상세 화면을 연 상태에서 완료 결과 자동 갱신.
9. 결과 복사, 사용량·세션 정보 펼치기, 실패·중단 표시.
10. 사용 가이드 열기·닫기, 프로젝트 선택 후 새로고침.
11. 모바일 프로젝트 추가, 작업 폼, 가이드. 별도 Chrome에서 실제 viewport 크기 확인.
12. Escape로 모달 닫기, 서버 연결 실패 안내, 자동 재연결과 버튼 복구.

## 반응형 화면

Chrome의 실제 viewport를 1440, 1024, 768, 390, 360px로 지정해 확인했다.
본문의 가로 넘침이 없고 모바일 프로젝트 추가 버튼과 가이드가 보인다.
칸반 열은 좁은 화면에서 보드 안쪽으로 가로 스크롤한다.
데스크톱과 모바일의 첫 화면·카드가 있는 보드·상세·작업 작성 화면 PNG를 열어 확인했다.
Orca 내장 브라우저는 앱 패널 크기의 영향을 받으므로 정확한 반응형 크기는 별도 Chrome 검증을 기준으로 한다.

## 재현

```bash
python3 -m unittest discover -s tests -v
node --check web/app.js

# Chrome 화면 검증 도구: 앱 실행에는 설치할 필요 없음
npm install --prefix .local/browser-tools --no-audit --no-fund playwright
# 기본 빈 작업 공간 서버(4310)가 실행 중인 상태에서
node scripts/responsive_smoke.cjs
# 임시 데이터와 자체 서버로 실행되므로 준비가 필요 없음
node scripts/populated_smoke.cjs
```

Chrome 기본 경로는 macOS `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`이다.
반응형 스크립트에서는 `KANBAN_CHROME`으로 다른 경로를 지정할 수 있다.
검증 도구는 별도 임시 Chrome 프로필을 사용한다.

## 로컬 증빙

Git에는 테스트 코드와 이 문서만 남기고, QA 데이터와 이미지는 `.local` 아래에 둔다.

- `.local/browser-qa-report.json`: 브라우저 클릭 검증 결과
- `.local/visual-qa/report.json`: 반응형 검증 결과
- `.local/visual-qa/welcome-1440.png`, `welcome-390.png`: 첫 화면
- `.local/visual-qa/board-desktop.png`, `board-mobile.png`: 테스트 카드가 있는 보드
- `.local/visual-qa/detail-desktop.png`, `new-task-mobile.png`: 상세와 모바일 작성 화면

실제 사용 DB `.local/kanban.sqlite3`에는 QA 프로젝트나 카드를 넣지 않았다.
기존 `unified-kanban`의 Git 상태는 작업 전후 동일했다.
이 작업에서 기존 프로젝트 파일·DB·서비스·설정을 변경하지 않았다.


## 배경 클릭 닫기와 요청별 사용 내역

- Python 23개, 브라우저 시나리오 16개 통과.
- 실제 Chrome에서 배경 클릭 닫기, 내부 클릭 유지, 내부에서 외부로 선택 드래그 유지, 모바일 안내창 닫기를 검증.
- Codex 모델·도구·스킬 참조와 Claude 모델·하위 에이전트·명시적 스킬 호출 표시를 검증.
- 다음 요청에 이전 도구·스킬이 섞이지 않고 이전 대화 이력에 남는지 검증.
- 합성 로그와 임시 DB 사용, 유료 모델 호출 없음.

## 대화별 사용 내역 UI

- 대화 요약에 스킬·MCP·에이전트 배지를 표시하고 펼치면 해당 요청·답변·전체 항목을 표시.
- 최신 요청·답변 중복 표시는 제거하고 MCP 서버/도구를 일반 도구와 분리.
- 브라우저 17개 시나리오 통과. 실제 서비스의 데스크톱 및 390px 모바일 상세창 표시와 가로 넘침 확인.

## 프롬프트별 요청·답변·사용 내역 묶음

브라우저 18개 시나리오 통과. 접기 없이 요청 → 답변 → 스킬/MCP/에이전트 순서와 세션 ID 표시를 검증했습니다. 실제 서비스의 데스크톱·390px 모바일 레이아웃도 확인했습니다.

## Codex / Claude Code 재검증 (2026-09-27)

- 실행 중인 실제 서비스에서 Codex 3개 세션(16개 요청), Claude Code 2개 세션(첫 페이지 각 30개 요청)의 요청·답변·세션 표시를 API 기록과 대조.
- Claude 두 세션의 이전 기록 더 보기, 중복 방지, 양쪽 모바일 가로 넘침과 배경 클릭 닫기를 확인. 브라우저 오류 없음.
- `node scripts/live_collection_check.cjs`로 실제 서비스 읽기 전용 검증을 재실행할 수 있습니다. 결과는 `.local/collection-qa/live-verification.json`에 저장합니다.
- 별도 합성 로그 테스트는 Codex MCP·하위 에이전트와 Claude MCP·스킬·하위 에이전트의 요청별 표시까지 검증합니다. 새 유료 모델 호출은 수행하지 않습니다.

## AI 협업 준비 기능 — 2026-11-09

| 검증 | 결과 |
| --- | --- |
| 기존 자동 테스트 포함 전체 실행 | 123개 통과 (`python3 -m unittest discover -s tests`) |
| 협업 데이터 감소 감지 추가 후 업데이트 테스트 | 4개 통과 (`python3 -m unittest tests.test_update_db -v`) |
| 실제 HTTP·SQLite·Chrome | 기본값 저장, 협업별 담당 유지, 새 프로젝트 등록, 수정·보관·복원 통과 |
| 서버 프로세스 재시작 | 목표·담당·변경 이력 복원 확인 |
| 실패·동시 수정 | 저장 실패 시 입력 유지, 재시도 중복 방지, 오래된 버전 저장 거절 |
| 입력·보호 | Shift+Enter, 한글 IME, HTML 삽입 방지, Host·Origin 차단, CSP 오류 없음 |
| 화면 | 320·390·768·1100·1920px에서 홈·설정·협업 상세 가로 넘침 없음 |
| 기존 원격 UI | 연결·검색·상세·일시정지·해제 후 기록 유지 통과 (`node scripts/remote_smoke.cjs`) |
| 실제 로컬 DB | 적용 전 백업, 적용 후 무결성·기존 기록 수 유지 확인 |
| 모델·노력 선택 추가 | 관련 Python 테스트 17개 통과. 기존 담당에 노력 ‘보통’ 적용, 저장·복원·이전 요청 재시도 확인 |
| 모델 선택 UI | 도구별 목록, 모델 변경 시 보통 선택, 지원 노력 제한, 조절 미지원 비활성화, 협업별 노력 유지 통과 |
| 홈 배치 수정 | 320~1920px 8개 화면에서 역할·중앙 안내·하단 입력창 겹침 없음. 입력창 확장 후에도 본문 공간 유지 |

재현: `node scripts/collaboration_smoke.cjs`. 임시 DB·서버만 사용하고 종료 시 정리한다.
스크린샷: `.local/collaboration-qa/`. 실제 AI 호출·원격 작업 실행·모델 한도 감지는 이번 검증 범위에 포함하지 않는다.

### 모델 목록 자동 갱신 — 2026-11-09

| 검증 | 결과 |
| --- | --- |
| 목록·통신 테스트 | 10개 통과 (`python3 -m unittest tests.test_model_catalog tests.test_model_transport -q`) |
| 생성 요청 차단 | Claude `initialize`, Codex `initialize`·`initialized`·`model/list`만 허용. 프롬프트·턴 시작 요청 거절 확인 |
| 캐시·실패 | 24시간 주기, 중복 조회 방지, 실패 시 목록·성공 시각 유지, 서버 재시작 복원, 저장 실패 안내 통과 |
| 화면 | 수동 갱신·오류·목록에서 사라진 모델에도 저장 전 선택·노력·기존 기본값 유지. 기존 협업 브라우저 검증 통과 |
| 실제 CLI | 설치된 Claude·Codex의 초기화·목록 요청으로 모델 버전·노력 정보 수신 확인. 생성 요청 없음 |
| 실제 Ollama | 연결되지 않은 상태의 안내 확인. 정상 응답·노력 지원은 합성 메타데이터로 검증 |

실제 화면: `.local/collaboration-qa/model-refresh-live.png`. 외부 실행 권한·AI 응답·사용량은 시험하지 않았다.

### Main AI 직접 실행 — 2026-11-09

| 검증 | 결과 |
| --- | --- |
| 전체 회귀 | 실행 기능 추가 후 142개 통과. 후속 취소 처리 보강 후 실행·협업·업데이트 관련 20개 재검증 통과 |
| 실행 저장 | 요청 재시도 중복 방지, 목표·모델·노력 스냅샷, 출력 커서·분할 저장, 누락된 완료 신호 실패 처리 |
| 작업본 | 임시 Git 저장소에서 원본 보존·별도 파일 수정·미커밋 변경 차단 확인 |
| 중단 | 하위 프로세스 종료, 긴 입력을 읽지 않는 CLI 중단, 실행 중 수정·중복 시작 차단. 서버 강제 종료 시 파이프 단절로 종료 확인 |
| 브라우저 | 런처 키·HttpOnly 쿠키, 비인증·교차 출처 실행 차단, 출력 HTML 삽입 방지 |
| 재접속 | 새로고침 후 동일 실행·출력 복원. 서버 재시작 후 중단 기록 유지, 자동 재실행 없음 |
| 실제 Claude·Codex | 각각 읽기 전용 짧은 응답과 별도 Git 작업본 파일 편집 성공. 원본 변경 없음 |
| 실제 DB 적용 | 적용 전 백업, 무결성 정상, 기존 카드·협업 기록 수 유지 확인 |
| 화면 | 실행 화면 320·390·768·1440px 가로 넘침 없음 |

재현: `python3 -m unittest tests.test_executions -v` (최종 9개 통과), `node scripts/execution_smoke.cjs`.
자동 재현은 임시 DB·작업본·가짜 CLI를 사용하며 AI 사용량은 발생하지 않는다. 실제 CLI 검증은 별도 임시 프로젝트에서 수행했다.
스크린샷: `.local/collaboration-qa/execution-complete.png`, `execution-stopped.png`.
미검증: 실제 잠자기·재부팅·전원 차단, 원격 실행, 자동 협업·모델 인계.

## 원격 실행·자동 협업·담당 인계 — 2026-11-10

| 검증 | 결과 |
| --- | --- |
| 전체 Python 회귀 | **161개 통과** (`python3 -m unittest discover -s tests -q`) |
| 협업 화면 | `collaboration_smoke.cjs`: 기본값·모델·노력·멀티라인·보관·충돌·15개 반응형 화면 통과 |
| 직접 실행 | `execution_smoke.cjs`: 브라우저 실행 권한, 작업본 격리, 출력, 재접속, 하위 프로세스 중단 통과 |
| 자동 협업 | `workflow_smoke.cjs`: 5단계·실제 sandbox 검증 명령·변경 확인·승인 반영·동시 실행 설정 통과 |
| 담당 교체 | `quota_handoff_smoke.cjs`: 구조화된 한도 오류 → 사용자 Claude 선택 → 같은 작업본 재개·반영 통과 |
| 원격 화면 | `remote_execution_smoke.cjs`: 실행 허용·해제, 동시 실행 수, 원격 모델, Claude/Codex 인계·재접속 통과 |
| 원격 전송 | 실제 hc subprocess 형식으로 응답 유실·중복 수신·취소 선도착·권한 해제·원격 자동 협업 검증 |
| 보존 검사 | 기존 카드·협업 외에 실행·자동 협업·원격 커서 테이블 감소도 업데이트 성공 판정 차단 |
| 로컬 실제 DB | 백업 후 최신 서버 실행. **기존 카드 1,049개 유지**, 사용자 AI 작업은 새로 실행하지 않음 |

### 실제 가상 Mac

- 기존 macOS VM의 사용자 인증을 사용했다. Main의 인증 파일을 복사하지 않았다.
- **실제 Herdr `hc` → 설치된 원격 엔드포인트 → 원격 감독 프로세스**를 거쳤다.
- Codex `gpt-6.1-sol`, Claude `claude-opus-5-5`의 실제 응답을 Main에서 확인했다. 모델은 당시 CLI 목록에서 선택했다.
- **Codex 설계 → Claude 구현 → Python unittest → Codex 확인 → Claude 검수**를 실행했다.
- 첫 검수는 설명과 최종 JSON이 섞여 안전하게 정지했다. 최종 메시지 판독을 수정하고 회귀 테스트를 추가했다.
- VM의 이전 Codex 설치에는 `codex-code-mode-host`가 빠져 있었다. 설치된 정식 패키지의 실행 파일·보조 파일을 함께 맞춰 도구 호출을 복구했다.
- 같은 작업본에서 재개한 뒤 검증·검수 통과, 패치 확인, **폐기 가능한 QA 원본에 명시적 반영**까지 확인했다.
- Main 측 Gateway 재생성 후 원격 출력 이어받기를 확인했다.
- VM 재부팅 후 **반영 완료 상태·9개 실행 시도**가 유지되며 재실행되지 않음을 확인했다.
- 이 실행 검증은 VM의 로컬 SSH 경로를 Herdr로 연결했다. Tailscale 경로 검증은 앞의 별도 기록을 참고한다.

### 보호와 한계

| 항목 | 구현·검증 범위 |
| --- | --- |
| 한도 인식 | 명확한 오류 코드만 분류. 토큰 추정이나 AI의 일반 문장으로 판정하지 않음 |
| 승인 | 검증한 지문·사용자 확인 지문·원본 Git 상태를 확인. 패치 생성 중 파일 변경 차단 시험도 통과. 자동 커밋·푸시 없음 |
| 실행 보호 | Codex CLI 샌드박스, Claude 제한된 파일 도구, Ollama 경로·심볼릭 링크 차단 |
| 검증 명령 | macOS sandbox에서 홈 쓰기·네트워크 소켓 차단 시험 통과 |
| Ollama | 모의 응답으로 도구 왕복·완료 판정·클라우드 거부·경로 보호 검증. **실제 모델 실행은 미검증** |
| 전원·잠자기 | 프로세스 강제 종료·서버 재시작과 VM 재부팅 확인. 호스트의 강제 전원 종료·잠자기는 이번에 시험하지 않음 |
| 실행 UI | 비대화형 실행과 출력 확인. 범용 웹 터미널·임의 셸 입력은 제공하지 않음 |
| 보관 | 작업본·패치 자동 삭제 없음. DB 백업만으로 작업 파일까지 복원되지는 않음 |

로컬 QA 증거: `.local/collaboration-qa/`, `.local/vm-qa/execution-*-evidence.json`.
개인 인증·실제 대화가 포함될 수 있는 QA 파일은 Git에 포함하지 않는다.

- 마지막 조회 최적화 후 관련 26개, 패치 생성 중 변경 보호를 포함한 워크플로 10개 테스트를 추가로 통과했다. 테스트 VM은 종료하고 임시 Herdr 실행 경로는 제거했다.

### 새 프로젝트 Git 자동 준비 — 2026-11-10

- Git 없는 폴더·최초 커밋 없는 저장소: 로컬 Git과 최초 커밋 자동 준비. 기존 파일·`.gitignore` 보존, 로컬 파일 제외 규칙 추가.
- 기존 커밋·미커밋 변경·스테이징된 최초 파일·상위 저장소·손상된 `.git` 보호 확인. 같은 프로젝트의 준비·반영 잠금 공유.
- 읽기 전용 실행은 Git을 생성하지 않음. 준비 전 실패 기록을 이어받으면 새 작업본 생성.
- 단위·통합 테스트 26개 통과: 새 프로젝트의 설계→구현→검증→검수→승인 반영까지 가짜 CLI로 검증. 실제 AI 호출 없음.
- 브라우저 검증: Git 없는 폴더에서 실행, 자동 준비 안내, 원본 분리, 새로고침 시 중복 실행 방지.

## 실제 작업 스테이지·계획 승인·질문 — 2026-11-11

| 검증 | 결과 |
| --- | --- |
| 전체 Python 회귀 | **173개 통과**. 이후 원격 diff 응답 크기 제한 변경에 관련 4개 추가 통과 |
| 브라우저 | 협업 CRUD·직접 실행·자동 협업·한도 인계·원격 실행의 5개 스크립트 통과 |
| 계획 승인 | 설계만 실행한 뒤 대기. 수정본 저장·재접속·승인 버전 충돌·승인 전 구현 차단 확인 |
| 질문·지시 | 질문은 읽기 전용. 추가 지시 보존, 최신 출력 추적·기록 선택, 직접 실행 diff 확인 |
| 스테이지 | 실제 실행 중에만 활성 효과. 승인 대기·중단 시 정적 표시, 역할·담당·모델 표시 |
| 반응형 | 320·390·768·1440px 작업 화면 검증. 변경 검토의 긴 코드 지문 줄바꿈 보완 |
| 조회 UX | 실행 권한 없는 창에서 diff 조회 가능, 반영은 차단. 이력의 펼침 상태 유지 |
| 실제 서버 | 백업 후 재시작. SQLite 무결성 정상, 기존 카드 **1,081개**와 협업 1개 보존 |

자동 검증은 임시 프로젝트·DB·가짜 CLI를 사용했다. 이번 변경 검증에서 실제 AI 호출과 사용자 프로젝트 반영은 하지 않았다. 원격 계획 승인은 모의 전송과 실제 감독 프로세스로 확인했으며, 두 Mac·Tailscale 실기기 경로를 이번에 다시 시험하지는 않았다.

재현: `python3 -m unittest discover -s tests -q` 및 `scripts/{collaboration,execution,workflow,quota_handoff,remote_execution}_smoke.cjs`.
백업: `.local/backups/kanban-20261111-133210.sqlite3`. 사용 흐름은 README, 남은 확장은 `AI_WORKSPACE_PLAN.md`에 기록했다.


## 2026-11-12 P0 확인 · P1 예시 화면 확장

기존 사용자 변경을 보존한 상태에서 확인했다. P1은 `docs/workspace-ui.html`의 격리된 UI 예시이며 실제 규칙 파일·도구 설치·업데이트를 변경하지 않는다.

- `python3 -m unittest discover -s tests`: 173개 통과.
- `node scripts/execution_smoke.cjs`, `node scripts/workflow_smoke.cjs`, `node scripts/remote_execution_smoke.cjs`: 통과. 실제 서버/작업본/RPC와 **모의 AI CLI**를 사용한다.
- `node scripts/workspace_ui_smoke.cjs`: 기존 16개 화면, 14개 흐름, 7개 해상도 통과.
- `node scripts/workspace_planning_smoke.cjs`: 프로젝트 작업 방식·도구함, 충돌/위임/비교/복구/초안/구성 고정 통과. 1366×768, 1440×900, 1920×1080, 2560×1440. 브라우저 오류·외부 요청 0건.
- `.local/workspace-ui-qa/planning-*.png`: 화면 캡처. 1366px 작업 방식 및 새 작업 모달 시각 확인.
- 설치 CLI: Codex 0.167.0, Claude Code 2.1.319. 실행기 옵션의 로컬 도움말 지원 확인. 실제 모델 호출은 미실행.
- 제약: Gradle 미지원, macOS 샌드박스·네트워크 차단, 작업본 2,000파일/32MiB, 검증 출력 8MiB. 자세한 상태표와 다음 실제 실행 과제는 `workspace-master-plan.html` 02-A 참조.

## PM 스킬 등록 · PM 보드 — 2026-11-13

기존 사용자 변경을 보존한 상태에서 추가했다. 커밋하지 않았다.

- `python3 -m unittest discover -s tests`: 369개 통과 (추가 전 333개. `tests/test_project_manager.py` 30개, `tests/test_pm_skills.py` 6개 추가).
- `node scripts/workspace_pm_smoke.cjs`: 10개 통과. 임시 DB·임시 프로젝트의 실제 서버와 실제 화면에서 에픽 추가, 작업 계획 저장, 순환 거부, 다른 창 충돌, 에픽 닫기, 새로고침 후 유지, 390px 가로 넘침 없음, 콘솔 오류 없음을 확인했다. 모델은 호출하지 않는다.
- `node scripts/workspace_app_smoke.cjs`: 36개 통과 (기존 화면 회귀 없음).
- `python3 scripts/register_pm_skills.py`: 실제 작업실 DB에 `pm-write-spec`, `pm-sprint-planning`, `pm-roadmap-update`, `pm-stakeholder-update` (버전 `kwp-02717ef`) 등록·활성화. Claude Code 2.1.323, Codex 0.168.0의 기본 모델·읽기 권한 조합에서 설치 파일·연결 확인 통과.
- **미검증**: 실제 모델 실행. PM 스킬의 대표 과제 검증은 기록하지 않았고, 스킬 본문과 PM 조율 기록이 실제 Claude·Codex의 설계 결과에 미치는 영향은 확인하지 않았다. 지침 전달은 모의 구성(시험용 도구 구성의 설계 단계 프롬프트에 본문 포함, `Engine._context`에 PM 기록 포함)으로만 확인했다.
- 한계: 원격 자동 협업에는 PM 기록이 전달되지 않는다. 에픽의 작업 자동 분해와 날짜 일정은 없다. 선행 작업 미완료는 시작을 막지 않고 위험으로만 표시한다.

## 아이디어·리서치 (웹 허용 실행) — 2026-11-13

사용자가 리서치 실행에 한해 네트워크 허용과 실제 모델 호출을 승인했다. 커밋하지 않았다.

- `python3 -m unittest discover -s tests`: 395개 통과 (`tests/test_research.py` 26개 추가, `tests/test_pm_skills.py`는 두 출처 9개 스킬 기준으로 갱신).
- `node scripts/workspace_pm_smoke.cjs`: 14개 통과. 리서치는 모의 CLI로 권한 없는 시작 거부, 진행 중 중단, 보고서·출처·사용량 표시, 초안 수정 후 채택(에픽·작업·선행 관계 생성)을 실제 화면에서 확인했다.
- `node scripts/workspace_app_smoke.cjs`: 36개 통과.
- **실제 모델**: `kanban.research.Manager`로 임시 DB에서 시장 규모 조사를 한 번씩 끝까지 실행했다. 두 실행 모두 보고서, 출처 링크, 에픽 1개와 작업 5개 초안을 반환했다.

| 담당 | CLI | 시간 | 웹 조회 | 토큰 (공급자 보고) | 출처 링크 |
| --- | --- | --- | --- | --- | --- |
| Claude Code | 2.1.323 | 171초 | 15회 | 162,769 (캐시 읽기 124,310 · 출력 12,572) | 22개 |
| Codex | 0.168.0 | 220초 | 4회 | 186,550 (캐시 입력 128,000 · 출력 5,908) | 6개 |

- 실행 조건: Claude는 기존 읽기 전용 설정에 `WebSearch`·`WebFetch`만 추가, Codex는 읽기 전용 샌드박스에 `--search`만 추가. 쓰기·명령 실행 도구는 없다.
- **미검증**: 보고서의 수치·출처 내용의 정확성, 악의적인 웹 페이지에 대한 지시 주입 저항, 시장 규모 외 네 유형의 실제 실행, 실제 작업실 DB와 화면에서의 실제 모델 실행.
- 실제 보고서 두 건은 `.local/research-samples/`에 있다.

## HTML 보고서 · 결정 질문 · 리서치 이어하기 — 2026-11-18

- 구현: `kanban/report_html.py`(MD→단일 HTML 변환과 세 가지 페이지), `kanban/task_report.py`(작업 보고서와 결정 질문 양식), 리서치의 HTML 자동 저장·AI 구성·이어하기·시간 제한 선택·모델과 노력 선택, 작업 준비의 결정 질문 대기와 답변 전달, 보고서 폴더(`research-reports/`, `task-reports/`)의 Git 변경 검사 제외, 재시작 후 브라우저 실행 권한 유지.
- `python3 -m unittest discover -s tests`: 414개 통과.
- `node scripts/workspace_reports_smoke.cjs`: 10개 통과. 임시 DB·임시 프로젝트의 실제 서버와 실제 화면에서 결정 질문 양식 표시, 답변 저장과 새로고침 후 유지, 잘못된 답 거부, 질문 HTML의 답변 모으기와 API 접근 차단, 작업 보고서 MD·HTML 저장과 새 창 보기(1440px·390px 가로 넘침 없음), 리서치 HTML 자동 저장과 보기, AI 구성 실패 시 보고서 유지, 보고서 폴더가 변경 검사에 걸리지 않음, 콘솔 오류 없음을 확인했다. 모델은 호출하지 않는다.
- `node scripts/workspace_pm_smoke.cjs`: 16개 통과. `node scripts/workspace_app_smoke.cjs`: 36개 통과.
- 실제 모델 확인: Claude Code에서 가장 싼 모델로 만든 대화를 조사와 같은 설정으로 이어받아 앞 내용을 기억하는 것을 확인했다(약 7천 토큰). 사용자가 실제 작업실에서 20분 제한에 걸린 조사를 이어받아 완료했다.
- **미검증**: 실제 모델이 결정 질문을 선택지 형식으로 내는 빈도와 품질, 실제 모델의 「AI 구성」 결과 품질, Codex의 실제 이어받기, 원격 컴퓨터 프로젝트에서의 결정 질문 답변 전달, 답변이 실제 설계 결과에 반영되는 정도.

## 리서치 후속 대화 — 2026-11-18

- 구현: 완료된 리서치에 이어서 질문(`POST /api/execution/research-ask`). 조사 때의 CLI 대화를 이어받고, 이어받기에 실패하거나 기록이 없으면 보고서와 이전 문답을 넘겨 새 대화로 답한다. 답이 끝난 문답은 MD·HTML 파일에 「후속 대화」로 저장한다.
- 자동 테스트(모의 CLI): `tests/test_research.py` 후속 대화 9개 — 대화 이어받기, 보고서 기반 대체, 모델·노력 변경, 한 번에 하나·중단, 시간 제한, 중복 요청, 재시작, 채택과 동시 진행.
- 브라우저 점검(모의 CLI): `scripts/workspace_pm_smoke.cjs` 17개 통과 — 입력 중인 질문이 3초 새로고침에 지워지지 않음, 답이 쌓임, HTML에 포함됨.
- 실제 모델로 확인하지 않음: 실제 Claude Code·Codex가 끝난 조사 대화를 이어받아 답하는지, 답변 품질.

## 검수의 「확인 못 함」 판정 — 2026-12-16

- 배경: 실제 작업실의 11/14 작업에서 AI 테스트가 결함을 찾지 못하고도 브라우저·클립보드를 확인할 수 없다는 이유로 불합격을 내, 구현·테스트를 세 번 반복한 뒤 멈췄다.
- 구현: 테스트·검수 판정을 `pass`/`fail`/`unverified`로 나눴다. `unverified`는 재구현 없이 멈추고 사용자의 항목별 확인을 기다린다(`flow-action`의 `confirm`). 모두 이상 없으면 다음 단계로, 문제가 있으면 구현으로 돌아간다. 확인은 검증한 코드 지문에 묶인다. 병렬 검수는 결함 유무가 갈릴 때만 의견 불일치로 본다. 기존 `approved` 형식의 응답도 그대로 읽는다.
- 사용자가 확인해 통과한 작업은 도구 비교 시험의 「독립 검수 통과」로 세지 않는다.
- `python3 -m unittest discover -s tests`: 430개 통과 (추가 전 423개).
- `node scripts/workspace_confirm_smoke.cjs`: 7개 통과(모의 CLI). 회귀 확인: `workspace_app_smoke` 36개, `workspace_reports_smoke` 10개, `workflow_smoke`, `parallel_review_smoke` 통과.
- 실제 모델(`scripts/real_verdict_check.py`, 임시 프로젝트, 각 1회): Claude Code와 Codex 모두 브라우저 확인만 남은 코드는 `unverified`, 속성 오타를 심은 코드는 `fail`로 판정했다.
- **미검증**: 실제 작업실 DB에서의 전체 흐름, 두 Mac 사이의 원격 확인 전달, Ollama 모델의 새 판정 형식 준수. 분업의 통합 검수는 아직 승인·거절 두 가지만 사용한다.

## 브라우저 확인 단계 — 2026-12-16

- 구현: `kanban/browser_check.py`. 검증 명령과 AI 테스트 사이의 선택 단계. 표준 라이브러리만으로 설치된 Chrome을 `--remote-debugging-pipe`로 조작한다(디버깅 포트 없음).
- 격리: Chrome 전체를 `sandbox-exec` 안에서 실행한다. 확인 대상 포트 하나만 접근할 수 있다. 이 때문에 Chrome 자체 샌드박스는 끈다(중첩 불가). 서버 명령은 작업본 사본에서 별도 샌드박스로 실행한다.
- 판정: 페이지 응답 실패, 처리되지 않은 스크립트 오류, 빈 화면, 응답 없음만 실패로 본다. 외부 주소가 차단된 페이지의 스크립트 오류는 차단의 영향일 수 있어 참고 사항으로만 남긴다. 검사를 실행하지 못하면 코드를 고치지 않고 멈춘다.
- `python3 -m unittest discover -s tests`: 443개 통과 (추가 전 430개). `tests/test_browser_check.py`는 실제 Chrome 159로 접근 차단, 숨김 파일·심볼릭 링크 차단, 멈춘 페이지, 서버 사본, 전체 흐름을 확인한다.
- `node scripts/workspace_browser_smoke.cjs`: 6개 통과(모의 CLI, 실제 Chrome). 회귀 확인: `workspace_confirm_smoke` 7개, `workspace_app_smoke` 36개, `workspace_reports_smoke` 10개, `workflow_smoke` 통과.
- 실제 모델(`scripts/real_browser_check.py`, 각 1회): Claude Code와 Codex 모두 코드와 글 보고서에 없고 캡처에만 보이는 번호를 정확히 읽었다.
- `scripts/remote_execution_smoke.cjs`는 이 변경 전부터 실패한다. 이전 화면 구조를 기준으로 작성되어 있어 갱신이 필요하다.
- **미검증**: 실제 프로젝트에서의 전체 흐름, 실제 원격 Mac에서의 실행, `npm` 개발 서버(작업본에 `node_modules`가 없으면 실행되지 않음), Ollama(캡처 없이 글 보고서만 전달). 원격 실행의 캡처 이미지는 Main 화면에 표시하지 않는다.

## 테스트 0건 구분과 가려진 내용 감지 — 2026-12-16

- 계기: 실제 프로젝트 한 곳에서 첫 작업을 원본 반영까지 진행하며 발견했다. 테스트가 없는 프로젝트가 "통과"로 표시됐고, 표 안쪽 스크롤에 가려진 행을 브라우저 확인과 AI 테스트가 모두 놓쳤다.
- 테스트 0건: unittest·pytest·node·cargo·go·swift·jest·vitest의 출력으로 판별한다. 다른 실행기의 출력은 종료 코드만 본다. 0건이면 AI 테스트·검수에 알리고, 화면·보고서에 통과와 구분해 표시하며, 도구 비교 시험의 근거로 쓰지 않는다. 종료 코드 5(Python 3.12+ unittest, pytest)도 0건으로 확인되면 코드 수정으로 되돌리지 않는다.
- 함께 고침: 검증 명령이 끝나기 전이나 실패한 뒤에도 "통과"로 표시되던 문제. 이 변경 전의 진행은 "명령 정상 종료 · 테스트 실행 수 기록 없음"으로 표시한다.
- 가려진 내용: 안쪽 스크롤이나 `overflow:hidden`에 글자가 가려지면 참고 사항으로 남긴다. 말줄임·접힌 영역·휴대폰의 가로 스크롤은 제외한다. 실패로 처리하지 않는다.
- `python3 -m unittest discover -s tests`: 448개 통과. `workspace_browser_smoke` 7개, `workspace_confirm_smoke` 7개, `workspace_reports_smoke` 10개, `workspace_app_smoke` 36개, `workflow_smoke` 통과.
- 재현: 그 결과물에 문제의 높이 제한을 되돌리면 가려진 행을 알리고, 수정본에서는 알리지 않는다.
- **미검증**: pytest·node·cargo·go·swift·jest·vitest는 출력 예시로만 확인했다. 바뀐 안내 문구를 받은 실제 모델의 판정은 확인하지 않았다. 첫 화면에 보이지 않는 탭 안의 내용은 감지하지 못한다.

## 클릭 확인 — 2026-12-16

- 구현: `kanban/browser_clicks.py`. 화면 측정과 캡처를 모두 마친 뒤 같은 Chrome에서 실제 마우스 입력으로 누른다. 눌러서 새로 나타난 버튼도 이어서 누르고, 다른 창에 가려지면 화면을 새로 열어 다시 찾아간다.
- 한도: 화면당 40개·60초, 전체 120초, 반복되는 버튼은 8개. 넘으면 누르지 않은 수를 표시한다.
- 안전: 프로젝트 서버는 사본에서 실행하므로 삭제 버튼을 눌러도 검증한 작업본은 바뀌지 않는다. 샌드박스에서 macOS 클립보드 접근을 막았고, 검사 전후 클립보드 변경 횟수가 같음을 테스트로 확인한다.
- 판정: 누른 뒤의 처리되지 않은 스크립트 오류, 응답 없음, 프로젝트 서버의 HTTP 5xx 화면만 실패다. 서버 없이 연 화면의 요청 실패와 외부 주소 차단으로 생긴 오류는 참고 사항이다.
- `python3 -m unittest discover -s tests`: 453개 통과. `workspace_browser_smoke` 8개, `workspace_confirm_smoke` 7개, `workspace_reports_smoke` 10개, `workspace_app_smoke` 36개, `workflow_smoke` 통과.
- 실제 모델(`scripts/real_click_check.py`, 각 1회): Claude Code와 Codex 모두 올바른 복사 화면은 직접 확인 요청 없이 통과, 열 순서를 바꾼 화면은 복사 기록을 근거로 실패로 판정했다.
- 재현: 같은 실제 프로젝트의 결과물에서 17개를 눌러 탭 5개의 내용과 17행 × 11열 복사를 기록했다. 문제의 높이 제한을 되돌리면 처음 보이지 않는 탭의 가려진 행도 알린다.
- **미검증**: 실제 작업실의 전체 흐름과 원격 Mac에서의 클릭 확인, 로그인이 필요한 앱. 선택 칸 조합을 모두 시험하지는 않는다.

## macOS 알림 — 2026-12-16

- 구현: `kanban/notifications.py`. DB가 바뀌면 3초 안에 확인할 일을 다시 모으고, 이전에 없던 것만 알린다. 마지막으로 본 목록을 저장하므로 재시작해도 반복하거나 놓치지 않는다. 한 번에 4개 이상이면 하나로 묶는다.
- 표시: `osascript` 알림은 누르면 스크립트 편집기가 열리므로, `osacompile`로 만든 전용 앱(임시 서명, Dock에 표시 안 함)을 사용한다. 작업 이름은 파일로 전달하며 스크립트 코드에 넣지 않는다.
- `python3 -m unittest discover -s tests`: 462개 통과. `workspace_confirm_smoke` 8개(알림 켜기·시험·끄기, 새 계획 알림 1회), `workspace_browser_smoke` 8개, `workspace_reports_smoke` 10개, `workspace_app_smoke` 36개, `workflow_smoke` 통과. 이 테스트들은 실제 알림을 보내지 않는다.
- 실제 Mac(macOS 27.0.1): 알림 센터가 앱의 알림을 접수하고 허용 여부를 묻는 것까지 시스템 로그로 확인했다. 대기 중인 알림 없이 앱을 실행하면 주소 열기 단계까지 진행한다.
- **미검증**: 허용한 뒤 배너가 보이는 모습, 배너를 직접 눌러 작업이 열리는 것, 원격 Mac 작업의 알림.

## 이미지 붙여넣기 — 2026-12-16

- 구현: `kanban/attachments.py`, `web/workspace-images.js`. 붙여넣은 이미지는 글 속 `[이미지 <내용 해시>]` 표시가 된다. 글이 가는 모든 곳(단계, 하위 작업, 원격, 리서치)에 표시가 따라가고, 프롬프트를 넘기기 직전에 그 프롬프트가 가리키는 이미지만 임시 폴더로 복사해 전달한다. 파일은 글을 보낼 때 DB 옆 `attachments/`에 저장한다.
- `python3 -m unittest discover -s tests`: 472개 통과. 자동 진행의 목표·승인한 계획 이미지가 이후 단계 AI에 전달됨, 원격 전송 1회, 이미지를 볼 수 있는·없는 Ollama 모델, 누락·초과 안내를 포함한다.
- 화면 점검: `workspace_app_smoke` 37개, `workspace_confirm_smoke` 8개, `workspace_browser_smoke` 8개, `workspace_reports_smoke` 10개, `workflow_smoke` 통과. 실제 화면에서 붙여넣은 곳은 대화와 작업 목표이며, 다른 입력칸은 같은 공통 코드를 쓴다.
- 실제 모델(`scripts/real_image_check.py`, 각 1회): Claude와 Codex 모두 대화, 이어받기, 작업 목표, 리서치 명령과 그 후속 질문에서 이미지를 읽었다. 이어받기부터는 이미지에만 있는 다섯 자리 숫자로 확인했다. 리서치는 웹 검색을 끄고 시험했다.
- `remote_execution_smoke` 통과. 바뀐 설정 주소와 대화 탭에 맞게 고쳤고, 256KB가 넘는 붙여넣은 이미지가 별도 프로세스의 원격 수신부로 한 번만 전송되는 것을 추가했다(같은 Mac 안의 모의 원격).
- `execution_smoke` 통과. 서버 재시작 뒤 실행 권한이 끊긴다고 가정하던 오래된 단언을 현재 동작(권한 유지, 중단된 실행은 자동으로 다시 시작하지 않음)에 맞게 고쳤다.
- **미검증**: 실제 macOS 클립보드에서 ⌘V로 붙여넣기, 실제 원격 Mac으로 전송, 실제 Ollama 이미지 모델, 실제 모델로 자동 진행 전체를 이미지와 함께 실행.

## 칸반 기록 화면 점검 정리 — 2026-12-16

- `populated_smoke`: Orca와 4311 서버 없이 실행되도록 고쳤다. 앱에서 빠진 카드 작성·수정·명령 복사 확인은 빼고, 현재 기능(상태별 열, 결과 복사, 사용량, HTML 이스케이프, 도구·프로젝트 필터, 보관·복원, 390px)을 확인한다. 복사는 페이지 안에 기록하며 실제 클립보드는 쓰지 않는다. 연속 2회 통과. 빠진 카드 작성 기능을 시험하던 `browser_smoke.py`는 삭제했다.
- 작업실 서버를 끄고 실행: `collection_smoke`, `grouping_smoke` 10개, `obsidian_smoke` 16개, `search_smoke` 12개 통과.

## 검증 환경과 멈춤 상태 수정 — 2026-12-16

PR 1번 리뷰에서 먼저 고치기로 한 항목이다.

- 검증 도구: nvm 등 홈 폴더에 설치한 도구의 설치 폴더만 읽게 한다. 홈 폴더 전체는 열지 않는다. 이 Mac의 nvm `npm`이 검증에서 항상 실패하던 문제를 재현하고 수정했다.
- 패키지(`kanban/dependencies.py`): 원본의 `node_modules`를 검증 동안만 복제하고, `.venv`는 읽기 전용으로 쓴다. 브라우저 확인의 서버 명령도 같다. 프로젝트가 원래 쓰거나 선언한 패키지가 없을 때만 환경 문제로 멈추고, AI가 선언 없이 쓴 패키지는 코드 오류로 남긴다.
- 판정: 설명 문장이나 코드 블록 사이의 JSON도 읽는다. 서로 다른 판정이 섞이거나 판정이 없으면 같은 단계를 한 번 더 요청하고 멈춘다.
- 실패 내용: 긴 출력의 앞 100개 조각 대신 명령이 마지막에 출력한 12,000자를 구현 담당에게 전달한다.
- 폴링: 자동 진행·분업·원격·수집·도구 비교의 반복 확인이 DB 오류 뒤에도 계속된다. 오류는 서버 로그에 남긴다.
- 멈춤 상태: 반영 중단 정리, 작업본 생성 실패 뒤 재개, 수정 요청 전 변경으로 되돌리기, 규칙 초안 버리기를 추가했다.
- 변경 패치는 사용자의 Git 표시 설정(`diff.noprefix`, `color.ui` 등)에 영향받지 않는다.
- 자동 시험: `tests/test_dependencies.py`, `tests/test_flow_exits.py`. 화면: `scripts/workspace_exits_smoke.cjs` 4개.
- **미검증**: 실제 모델의 재요청 응답, pnpm·yarn·Volta·pyenv, 홈 폴더에 설치한 cargo·go, 실제 원격 Mac.

## 분업 수정 — 2026-12-16

PR 1번 리뷰의 분업 항목이다.

- 원본 변경 확인에서 앱이 저장한 `task-reports/`, `research-reports/`를 제외한다. 사용자 파일이 바뀌면 지금처럼 반영을 막는다.
- 수정 범위에 적은 폴더(`src`, `src/`, `./src`)가 그 안의 파일을 포함한다.
- 시간 한도는 하위 작업과 통합 검증이 실제로 실행된 시간만 센다. 재할당으로 교체된 작업의 시간도 포함한다.
- 통합 반영 뒤 Main의 하위 작업도 반영됨으로 닫힌다. 통합을 기다리는 하위 작업은 "내 확인 필요"와 알림에 나오지 않는다. 하위 작업의 계획 확인은 계속 나온다.
- 반영이 끝난 분업은 종료·일시정지로 상태가 바뀌지 않는다. 반영이 끊긴 분업은 원본과 대조해 반영됨·다시 반영·종료로 정리한다.
- 재할당한 작업에는 선행 작업부터 순서대로 변경을 합친다. 목표, 수정 범위, 수정 요청이 길어도 하위 작업을 만들 수 있다.
- 하위 작업과 도구 비교 시험의 작업본은 프로젝트가 아니라 작업본으로 분류한다. 이전 버전이 등록한 것은 서버 시작 때 폴더 위치로 구분한다.
- 자동 시험: `tests/test_graph_exits.py` 13개. 화면: `scripts/workspace_exits_smoke.cjs`의 분업 단계.
- **미검증**: 실제 모델로 진행한 분업, 실제 원격 Mac에 배정한 하위 작업. 긴 목표를 원격에 보내려면 원격 앱도 같은 버전이어야 한다.

## Ollama 긴 입력과 시간 제한 — 2026-12-17

- 문제 재현(Ollama 0.40.18, `qwen3:4b`): 19,340토큰 입력을 컨텍스트 4,096으로 보내면 오류 없이 2,050토큰만 읽고 정상 완료로 답했다. 앱은 컨텍스트를 지정하지 않아 컴퓨터별 기본값에 의존했다.
- 컨텍스트: 입력 길이에 맞춰 16,384부터 모델 한도까지 요청하고, 자르기 대신 거절을 요청한다. 거절되면 늘려서 다시 보내고, 모델 한도를 넘으면 오류로 멈춘다.
- 답변이 길이 한도에서 끊기면 완료로 처리하지 않는다. 컨텍스트를 늘려 최대 두 번 다시 요청한다.
- 남은 컨텍스트보다 큰 파일은 모델에 보내지 않고 더 작은 파일을 읽으라고 알린다.
- 시간: 전체 답변을 120초 안에 받아야 하던 방식을 스트리밍으로 바꿨다. 첫 응답은 30분, 그 뒤에는 새 출력 없이 5분까지 기다린다. 실행 한 번의 30분 제한은 그대로다.
- 실제 모델: `scripts/real_ollama_check.py`의 설계·구현·검수 통과. `--context`로 19,474토큰과 32,212토큰 입력의 맨 앞 내용을 찾았고, 두 번째는 139초 걸렸다. 입력 초과와 답변 끊김 뒤의 재시도도 확인했다.
- 자동 시험: `tests/test_ollama_execution.py` 12개.
- **미검증**: `qwen3:4b` 외의 모델, 메모리가 작은 컴퓨터의 큰 컨텍스트, 이미지 모델, `truncate` 옵션이 없는 이전 Ollama 버전.

## 진행 상태 표시 수정 — 2026-12-17

- PM 진행률: 완료한 작업은 보관해도 프로젝트와 에픽의 진행률에 포함하고 "보관됨"으로 표시한다. 완료하지 않고 보관한 작업은 전처럼 세지 않는다.
- 반영됨 표시: 원본에 반영한 뒤 질문만 했으면 답변의 성공·실패와 관계없이 반영됨을 유지한다. 새 실행이 진행 중이거나 파일을 수정할 수 있는 직접 실행을 한 뒤에는 새 실행의 상태를 표시한다. 분업으로 반영한 작업도 같다.
- 자동 시험: `tests/test_workspace_overview.py`, `tests/test_project_manager.py`. 화면: `scripts/workspace_pm_smoke.cjs`의 보관 단계.

## 리뷰 마지막 항목 — 2026-12-17

- 리서치: AI 구성과 이어서 하기가 차례를 기다린 뒤 최신 기록을 다시 읽는다. AI 구성은 자기 항목만 고치므로 동시에 저장된 후속 답변을 덮어쓰지 않는다.
- 토큰 사용량: 16,000자마다 나뉘어 저장된 출력을 이어 붙여 읽는다. 전에는 답변이 길면 도구 비교에서 사용량이 "확인되지 않음"이 될 수 있었다.
- 프로젝트 화면의 작업·완료 수에 보관한 완료 작업을 포함하고 개수를 함께 표시한다. PM 보드와 같은 기준이다.
- PM 진행 보고의 날짜는 이 컴퓨터의 시간대를 따른다.
- 새 테스트 5개가 수정 전 코드에서 실패하고 수정 후 통과하는 것을 확인했다. 화면: `scripts/workspace_pm_smoke.cjs`의 보관 단계.

## 실제 모델 분업 — 2026-12-17

`scripts/real_graph_project_check.py`: 임시 Python 프로젝트를 하위 작업 3개로 나누고 Claude와 Codex로 실행한다. 두 개는 동시에, 세 번째는 두 결과를 이어받아 구현한다. AI가 쓴 계획을 그대로 승인하고, AI에게 보여 주지 않은 테스트로 최종 결과를 채점한다.

- 결과: 4번 실행해 네 번째에 설계부터 원본 반영까지 통과했다(실행 17회, 3분 30초). 동시 실행, 폴더 수정 범위, 진행 중 저장된 보고서, 반영 전 원본 유지, 반영 뒤 하위 작업 정리를 함께 확인했다.
- 1차: 명령을 실행할 수 없는 검수 담당이 프로그램이 이미 확인한 테스트 통과와 변경 파일 범위를 사용자에게 다시 물었다. 이제 테스트·검수 단계에 검증 명령 결과와 바뀐 파일 목록을 전달한다. 2차 이후 이 요청은 나오지 않았다.
- 2·3차: 테스트 담당과 검수 담당이 과제가 정하지 않은 동작을 반대로 해석해 멈췄다. 과제 문장을 고쳤다. 이제 이전 판정과 사용자 결정을 다음 구현·테스트·검수 단계에 전달하고, 충돌하는 해석은 사용자에게 묻도록 요청한다.
- 3차: 하위 작업의 실행 횟수 한도 10회가 재개 직후 소진되었다. 20회로 늘렸다. 전체 실행 시간 한도는 그대로다.
- 자동 시험: `tests/test_flow_exits.py`.
- **미검증**: 네 번째 실행에서는 불승인이 없어, 판정이 충돌할 때 실제 모델이 사용자에게 묻는지는 확인하지 못했다. 실제 원격 Mac의 하위 작업.

## 사진 크게 보기와 실제 Mac 확인 — 2026-12-17

- 사진 보기: 첨부 이미지와 브라우저 확인 캡처를 누르면 새 탭 대신 현재 화면 위에 연다. ×, Esc, 사진 바깥을 눌러 닫고 "원본 크기"로 볼 수 있다. 보내기 전의 사진도 원본 크기로 보이며 작성 중인 글은 그대로 남는다. ⌘을 누른 채 누르면 전처럼 새 탭에서 연다(보낸 사진과 캡처).
- 화면 점검: `workspace_app_smoke` 37개, `workspace_browser_smoke` 8개에 열기·닫기·새 탭 없음·수정 창 유지 확인을 추가했다.
- ⌘V(macOS 27, Chrome): `screencapture`로 클립보드에 넣은 실제 스크린샷을 시험용 서버의 대화 입력칸에 ⌘V로 붙여넣어 보냈다. 2200×1700 PNG가 원본 크기로 저장되고 표시되었다. 응답은 대역 CLI를 사용했다.
- 알림: macOS에서 앱의 알림을 허용한 뒤 배너가 아이콘과 함께 표시되고, 배너를 누르면 Chrome에 지정한 작업이 열리는 것을 확인했다. 시험 알림을 직접 보냈으며, 실제 작업 상태가 바뀌어 온 알림은 자동 시험으로만 확인했다.
- 알림을 처음 보내면 macOS가 허용 여부를 먼저 묻는다. 허용하기 전에는 배너가 보이지 않는다.
- 이 항목은 위 "macOS 알림"과 "이미지 붙여넣기"의 미검증 중 배너 표시·누르기와 ⌘V를 대신한다. **미검증**: Safari 등 다른 브라우저의 ⌘V, 원격 Mac 작업의 알림.

## 실제 작업 완주와 실행 권한 파일 — 2026-12-17

- 실제 작업실에서 작은 Python 도구 작업을 준비부터 원본 반영까지 자동 진행했다(Claude 설계·검수, Codex 구현·테스트). 실행 6회, 시작부터 검수 완료까지 약 3분, 재시도 없음. 반영 전에 AI가 만들지 않은 예시로 결과를 따로 확인했다.
- 알림: 계획 확인과 변경 확인이 필요해진 직후 macOS가 실제 알림을 표시한 것을 시스템 로그로 확인했다. 위 항목에서 자동 시험으로만 확인했던 부분이다.
- 발견한 문제: `KANBAN_DB`로 다른 DB를 쓰는 서버도 앱 폴더의 `execution-access.json`을 덮어썼다. 실제 서버를 띄우는 화면 점검을 돌리면, 실행 중인 작업실을 `./kanban open`으로 새로 열 때 실행 권한을 연결하지 못했다.
- 수정: 권한 파일을 DB와 같은 폴더에 둔다. 기본 DB를 쓰면 위치가 그대로다. 새 테스트가 수정 전 코드에서 실패하고 수정 후 통과하는 것을 확인했다(`tests/test_launcher.py`).

## 브라우저 확인의 가로 폭 전달 — 2026-12-17

- 발견한 문제: 실제 작업에서 AI 테스트 담당이 가로 넘침이 0px인지 1px인지 알 수 없다며 사용자 확인을 요청하고 멈췄다. 브라우저 확인은 폭을 재고 있었지만 2px 이상 넘칠 때만 알렸다.
- 수정: 화면·내용·넘침 폭을 넘침이 없어도 숫자로 전달하고, 가로 넘침은 이 숫자로 판단하라고 안내한다. 참고 사항으로 표시하는 기준(2px 이상)은 그대로다.
- 실제 Chrome으로 데스크톱·모바일에서 넘침 0px·1px·20px이 그대로 전달되는 것을 확인했다. 모바일에서 내용이 넓으면 Chrome이 축소하면서 1px 크게 잴 때가 있다(30px → 31px).
- 이후 실제 작업(보고서 목록 HTML 페이지)에서 테스트 담당(Codex)과 검수 담당(Claude)이 이 숫자로 넘침 0px을 판단했고, 폭을 다시 재 달라고 묻지 않았다.

## 기존 테스트 파일 규칙 안내 — 2026-12-17

- 발견한 문제: 실제 작업에서 구현 담당이 기존 테스트 파일에 새 테스트를 덧붙여 보호 장치가 작업을 멈췄다. 준비·설계·구현 AI 누구에게도 이 규칙을 알리지 않았고, 설계도 같은 파일에 추가하라고 적었다. 멈춘 뒤 재개해도 되돌릴 파일을 전달하지 않았다.
- 수정: 준비·설계·구현 단계에 기존 테스트 파일·검증 설정을 바꾸지 말고 새 테스트는 새 파일에 쓰라고 안내한다. 멈추면 바뀐 파일 이름을 표시하고, 재개하면 그 파일을 되돌리라고 구현 담당에게 전달한다. 멈추는 기준은 그대로다.
- 대역 AI로 "기존 파일에 덧붙임 → 멈춤 → 재개 → 되돌리고 새 파일에 작성 → 검수 통과"를 확인했다. 이 테스트는 수정 전 코드에서 실패한다.
- 이후 실제 작업(보고서 목록에 조사 주제 표시)에서 목표에 이 규칙을 적지 않았는데도 설계(Claude)가 새 테스트 파일을 계획했고, 구현(Codex)은 구현 실행 5회 모두 기존 테스트 파일을 바꾸지 않았다.
- 확인하지 못함: 멈춘 뒤 재개했을 때 실제 AI 모델이 파일을 되돌리는지.

## 사소한 지적과 중요도 기준 — 2026-12-17

- 발견한 문제: 실제 작업 하나가 실행 18회를 쓰고도 끝나지 않았다. 테스트 담당이 라운드마다 새로운 드문 문장부호 조합을 찾아 재구현을 요구했다. 지적에 중요도가 있었지만 기준을 알려 주지 않았고, 네 번 모두 중간이 포함돼 있었다. 낮음만 예외로 두는 것으로는 막을 수 없었다.
- 수정: 테스트·검수 AI에게 영향 기준의 중요도 정의를 전달한다. 낮음만 있으면 재구현하지 않고 변경·검증 화면과 작업 보고서에 남기며, 사용자가 골라 수정 요청에 넣을 수 있다. 중간 이상이 있으면 이전처럼 재구현하고, 낮음은 고치지 말라고 전달한다. 분업의 통합 검수에도 같은 기준을 적용한다.
- 실제 모델 비교(`scripts/real_verdict_check.py`): 완료 조건은 지켰지만 목표가 정하지 않은 동작이 남는 코드에 대해, 수정 전 안내문은 4회(Codex 3, Claude 1) 모두 재구현으로 판정했다. 새 안내문은 4회 중 3회 통과로 판정하고 지적을 낮음으로 남겼다. 나머지 1회(Codex)는 이메일 주소 처리를 중간으로 판단했다.
- 두 모델 모두 실제 데이터에서 틀리는 코드, 목표가 정한 주소를 빼지 않는 코드, 오타가 있는 코드는 새 안내문에서도 재구현으로 판정했다.
- 대역 AI로 "중간+낮음 → 한 번 수정 → 낮음만 남음 → 검수 → 변경 확인 → 골라서 수정 요청"을 확인했다(`tests/test_flow_exits.py`, `scripts/workspace_confirm_smoke.cjs`).
- 이후 실제 작업(보고서 목록에 조사 정보 표시)을 새 기준으로 끝까지 진행했다. 실행 7회, 재시도 없음. 검수 담당(Claude)이 찾은 드문 입력 지적 2건은 낮음으로 남았고 재구현을 부르지 않았다.
- 확인하지 못함: 실제 모델의 분업 통합 검수. 중요도는 AI의 판단이라 재구현이 반복될 가능성은 줄었을 뿐 남아 있다.

## 남은 지적을 두고 이대로 진행 — 2026-12-17

- 자동 수정 횟수를 다 썼거나, 같은 지적이 반복되거나, 교차 검토 후에도 의견이 다르면 남은 지적을 보여 준다. 사용자가 확인 표시를 하고 **이대로 진행**을 누르면 테스트 단계는 검수로, 검수 단계는 변경 확인으로 넘어간다.
- 검증 명령·브라우저 확인이 실패한 코드, 판정 이후 바뀐 코드, 검수를 마칠 실행 횟수나 시간이 부족한 경우에는 거부한다. AI가 확인하지 못한 항목이 함께 있으면 따로 묻는다. 도구 비교에서는 AI가 통과시킨 결과로 세지 않는다.
- 대역 AI로 테스트·검수·교차 검토에서 각각 확인했다(`tests/test_workflows.py`, `tests/test_parallel_reviews.py`, `scripts/workspace_confirm_smoke.cjs`).
- 실제 검수 AI(Claude·Codex)에 그대로 두기로 한 지적을 전달하자 둘 다 그 지적을 다시 문제 삼지 않았고, 함께 넣은 다른 결함은 둘 다 찾아냈다. Codex는 다른 동작(이메일 주소)을 새 문제로 보고 통과시키지 않았다.
- 확인하지 못함: 실제 작업에서 멈춘 뒤 이 버튼으로 끝까지 진행한 결과, 원격 컴퓨터에서의 동작.

## 키보드와 움직임 줄이기 확인 — 2026-12-17

- 발견한 문제: 실제 화면 작업 두 번에서 AI가 키보드 조작을 확인할 수 없다며 사용자 확인을 요청하고 멈췄다. 한 번은 움직임 줄이기 설정도 함께 요청했다. 브라우저 확인은 마우스 클릭만 했다.
- 수정: 같은 Chrome에서 실제 키 입력으로 Tab·Shift+Tab 순서, 초점이 있을 때와 없을 때의 화면 차이, Enter·Space·방향키·Esc의 동작을 기록한다. 움직임 줄이기를 켜고 다시 열어 기본 설정과 비교한다. 결과는 AI 테스트·검수와 변경·검증 화면에 전달한다.
- 실제 Chrome 시험: 초점 표시 제거, 마우스로만 되는 요소, 다른 요소에 가린 초점, Tab이 갇히는 입력란, 키를 누른 뒤의 오류와 멈춤, 설정을 무시하는 움직임, 설정을 켜면 사라지는 글자를 모두 찾았다. 날짜 입력란·라디오 묶음·대화상자와 짧은 길이로 움직임을 끄는 방식은 잘못 지적하지 않았다(`tests/test_browser_check.py`).
- 실제 모델 시험: 정상 시안은 Codex·Claude 모두 추가 확인을 요청하지 않고 통과로 판정했다. 초점 표시를 지운 같은 시안은 둘 다 결함으로 판정했다.
- 잰 시간: 클릭·키보드·움직임을 모두 포함해 작은 페이지는 평균 약 14초, 요소가 많은 긴 보고서는 28초. 요소가 40곳을 넘으면 앞의 40곳만 확인한다.
- 확인하지 못함: 새 검사를 넣은 실제 작업을 끝까지 진행한 결과, 화면 낭독기, 휴대폰 크기의 키보드 사용, 스크립트가 직접 그리는 움직임.

## 글자 입력 확인 — 2026-12-17

- 발견한 문제: 입력 양식이 있는 실제 화면 작업에서 AI 테스트가 금액·마감일의 경계값, 실시간 미리보기, 완료 뒤 돌아가기, 휴대폰 숫자 자판의 확인을 사용자에게 요청하고 멈췄다. 브라우저 확인은 글자를 입력하지 않았다.
- 수정: 같은 Chrome에서 보이는 양식에 예시 값을 적어 보내고 바뀐 내용을 기록한다. 이어서 빈칸, 문자가 섞인 숫자, 안내 문구나 설정에 나온 한도의 안팎, 어제·오늘·내일, 태그가 섞인 긴 글을 시험한다. 무엇이 맞는지는 AI가 목표와 비교해 판단한다.
- 실제 Chrome 시험: 한도 안팎의 처리, 자동 서식 뒤 커서가 튀는 칸, 태그를 HTML로 넣는 목록, 긴 글의 모바일 넘침, 보낸 뒤의 스크립트 오류, 입력 중 멈춤, 꺼진 보내기 버튼을 구분했다(`tests/test_browser_check.py`).
- 실제 모델 시험: 정상 양식은 Codex·Claude 모두 추가 확인 요청 없이 통과로 판정했다. 금액 상한을 열 배로 바꾼 양식은 둘 다 결함으로 판정했다. 첫 시험은 목표에 있는 테스트 파일을 자료에 넣지 않아 무효로 하고, 입력 조건만 담은 목표로 다시 했다.
- 확인하지 못함: 새 검사를 넣은 실제 작업을 끝까지 진행한 결과. 누른 뒤에 나타나는 칸, 파일 선택, 붙여넣기, 한글 조합 중의 동작, 실제 휴대폰 자판은 검사하지 않는다.

## 누른 뒤 나타나는 칸의 입력 확인 — 2026-12-18

- 발견한 문제: 참여 방법을 골라야 입력 칸이 나오는 실제 화면 작업에서 AI 테스트가 두 번 멈췄다. 입력 확인은 페이지를 열면 보이는 칸만 적었다.
- 수정: 선택 칸·탭·버튼을 눌러 새 칸이 나오는지 찾고(화면당 최대 25번), 나온 양식마다 새로 연 화면에서 같은 순서로 다시 눌러 입력 확인을 한다. 적는 동안 나타나는 칸과 보낸 뒤의 다음 단계도 다룬다. 한 화면에서 양식 4개까지 시간을 나눠 쓴다. 모바일 크기에서는 양식을 연 직후의 넘침도 잰다.
- 함께 고친 문제: `submit`이 아닌 “보냈어요” 같은 보내기 버튼을 찾지 못해 Enter로 보냈다. 안내가 하한과 상한을 따로 알려 주면 하한의 안팎만 시험했다.
- 실제 Chrome 시험: 두 선택지의 서로 다른 칸, 메뉴 안의 대화상자, 같은 대화상자를 여는 반복 버튼, 목록에 따라 나오는 칸, 두 단계 양식, 연 뒤의 모바일 넘침(`tests/test_browser_check.py`). 멈췄던 실제 화면은 두 방법 모두 적고 보내고 돌아오기까지 확인했고 브라우저 확인 전체가 약 43초 걸렸다.
- 실제 모델 시험: 정상 화면은 Codex·Claude 모두 추가 확인 요청 없이 통과로 판정했다. 금액 상한을 열 배로 바꾼 화면은 둘 다 결함으로 판정했다. 새 검사가 다루는 조건만 목표에 담아 시험했다.
- 확인하지 못함: 새 검사를 넣은 실제 작업을 끝까지 진행한 결과. 선택지를 오갈 때 적은 값의 유지, 나타난 칸에서의 키보드 순서와 초점 표시, 클립보드 권한 거부는 검사하지 않는다.

## 링크 이동과 누른 뒤의 Tab 순서 — 2026-12-18

- 발견한 문제: 화면을 잇는 실제 작업에서 AI 테스트가 두 가지 확인을 요청하고 멈췄다. 브라우저 확인은 다른 화면으로 가는 링크를 누르지 않았고, Tab 순서는 페이지를 연 상태에서만 봤다.
- 수정: 프로젝트의 다른 화면으로 가는 링크(화면당 최대 10개)를 마우스와 Enter로 열어 옮겨 간 화면과 돌아오는 링크를 기록한다. 누르면 Tab으로 갈 수 있는 곳이 바뀌는 요소(최대 5개)는 누른 다음 이어서 Tab을 따라간다. 새로 나타난 요소의 초점 표시와 Tab이 가지 않는 요소, 되돌렸을 때 처음과 같은지도 적는다.
- 실제 Chrome 시험: 열리지 않는 주소, 새 창, 이동을 막은 링크, 바깥 주소, 메뉴를 열어야 나오는 링크, 옮겨 간 화면의 오류, 보기 전환, 대화상자를 구분했다(`tests/test_browser_check.py`).
- 실제 모델 시험: 정상 화면은 Codex·Claude 모두 추가 확인 요청 없이 통과로 판정했다. 두 보기 모두에 링크가 보이게 바꾼 화면은 둘 다 결함으로 판정했다. 첫 시험은 변경 내역과 기존 테스트를 자료에 넣지 않아 모델이 그 확인을 요청했으므로, 화면 조건만 담은 목표로 다시 했다.
- 확인하지 못함: 새 검사를 넣은 실제 작업을 끝까지 진행한 결과. 브라우저의 뒤로 가기, 프로젝트 밖의 주소, 휴대폰 크기에서의 링크 누르기는 검사하지 않는다.

## 누른 줄이 사라진 뒤의 Tab 순서 — 2026-12-18

- 발견한 문제: 입금 목록이 있는 실제 화면 작업에서 정상 화면을 “더 갈 곳 없음”으로 적어, 자동 수정 2회를 쓰고도 작업이 멈췄다. 누른 줄이 사라지면 같은 자리로 올라온 다른 줄의 버튼을 시작점으로 잘못 봤다.
- 수정: 누른 뒤 실제로 초점이 있는 요소에서 시작한다. 초점이 어느 요소에도 없으면 그렇게 적는다. 더는 가지 않는 요소는 위치가 아니라 이름으로 비교해, 위로 올라온 줄을 사라진 것으로 적지 않는다.
- 실제 Chrome 시험: 줄이 사라지는 목록에서 초점을 옮기는 경우와 옮기지 않는 경우를 확인했다(`tests/test_browser_check.py`). 멈췄던 화면은 별도 스크립트로 Tab을 눌러 정상임을 확인했고, 고친 검사도 끝까지 이어진 순서를 적었다.
- 실제 작업: 틀린 지적임을 확인한 뒤 “이대로 진행”으로 검수를 받고 원본에 반영했다. 그대로 둔 지적은 작업 기록에 남았다.

## 작업 준비 목록의 개수 한도 — 2026-12-18

- 발견한 문제: 실제 작업이 시작하자마자 “작업 준비 목록 형식이 잘못되었습니다”로 멈췄다. AI가 확인 근거를 17개 적었는데 16개까지만 받았고, 안내문에는 이 한도가 없었다.
- 수정: 안내문에 evidence·excluded·questions·tools를 각각 16개 이하로 적으라고 쓴다. 참고용인 evidence와 excluded는 넘치면 앞의 16개만 쓰고 멈추지 않는다. 목록이 아닌 값은 그대로 거부한다.
- 자동 시험: `tests/test_team_preparation.py`. 멈췄던 실제 응답을 다시 넣어 통과하는 것도 확인했다.
- 실제 작업: 서버를 고친 코드로 다시 켜고 멈춘 작업을 재개해 끝까지 진행했다.

## 분업 통합 검수와 알림 — 2026-12-18

- 통합 검수에서 승인만 있고 판단 근거가 비어도 반영을 허용했다. 반려하면 이유가 사라져 재할당한 담당자도 원인을 볼 수 없었다. 두 경우 모두 수정 전 시험에서 재현했다.
- 명시적인 승인과 판단 근거를 요구한다. 승인과 상충하는 판정, 미확인 항목, medium 이상 지적이 있으면 반영을 막는다. low 지적만 있는 승인은 허용한다. 반려 이유는 통합 오류와 재할당 지시에 남긴다.
- 내부 통합 검수에는 flow_id가 없어서 실패하거나 1분 이상 걸리면 직접 지시 알림도 발생했다. 내부 프로젝트는 직접 지시 알림에서 제외했다. 일반 직접 지시의 시간 기준과 실패 알림은 유지했다.
- 실제 Chrome에서 분업 제안 시험이 실행 권한을 기다리다 멈췄다. 주소의 #home 전환은 인증 응답보다 먼저 일어나므로 시험에서 권한 요청의 성공 응답을 기다리도록 했다. 수정 후 3회 연속 통과했다. 병렬 검수 설정과 작업 중단·복구 화면 시험도 통과했다.
- 실제 Claude와 Codex가 임시 프로젝트에서 두 값을 따로 구현했다. 합계 41을 자동 검증에서 거부한 경우와, 양수만 검사해 자동 검증은 통과했지만 독립 검수가 목표 42와 다르다고 반려한 경우를 확인했다. 시험 스크립트가 두 번째 하위 작업을 재할당한 뒤 42로 고쳐 재검수하고 반영했다. 후자는 scripts/real_graph_check.py --review-defect 로 다시 시험할 수 있다.
- 실제 분업 시험에서 단어 세기와 표 출력을 병렬 구현하고 두 결과에 의존하는 명령줄 도구를 만들었다. 통합 전 원본 보존, 통합 검수, 반영 후 별도 정답 검사와 하위 작업 세 개의 종료를 확인했다. 별도 병렬 검수 시험에서도 테스트와 검수 각각 두 모델이 동시에 실행됐다.
- 알림 수신부를 기록기로 대체해 하위 작업별 계획 알림 3건과 부모의 통합 알림 1건을 확인했다. 반영 뒤 대기 알림은 0건이었다. 앱 빌드와 서명을 확인했고 AppleScript의 배너 출력과 주소 열기를 기록으로 바꿔 개별 작업·분업 화면·여러 건의 목록 주소를 확인했다. 실제 macOS 알림 센터 배너와 물리적 클릭, 별도 컴퓨터 연결은 확인하지 않았다.
- 최종 전체 자동 시험 552개가 901초 만에 통과했다. 실제 세 작업 분업 시험도 알림 수와 검수 근거를 통과 조건에 포함해 다시 성공했다.
- 장시간 시험에서 하위 작업, 원격 실행 모의 시험, 알림, 병렬 검수, 중단·재개 관련 64개를 매회 다른 순서로 실행했다. 02:50~07:03 사이 38회 연속 통과했다(누적 2,432회). 반복 구간은 실제 모델을 추가 호출하지 않았다.

## 로컬 자율 진행·예약·분업 복구 — 2026-12-18

- 예약을 일반 실행 대기와 함께 저장하니 서버 종료 시 일시정지됐다. 종료와 시작 처리에서 실행 전 예약을 유지하고 예약 시각이 지난 뒤 작업 버전과 보관 상태를 다시 확인한다. 수동 모드의 단계 정지, 읽기 전용 단계 중단 후 1회 복구, 한도 오류 시 대체 담당 전환을 격리된 작업본에서 시험했다.
- 첫 실제 분업 시험은 재할당 담당이 통합 명령을 직접 실행할 수 없어 확인을 요청했다. 임시 작업본에서 통합 명령을 따로 실행해 결과를 기록했다. 두 번째 시험은 최초 하위 목표의 값과 통합 목표가 충돌해 재시도 한도에서 멈췄다. 재할당 시 이전 구현 값과 현재 목표, 상위 검증의 책임을 구분했다.
- 수정 후 두 차례 실제 모델 시험에서 계획을 자동 승인하고 합계가 41이라 실패하자 오류에 명시된 파일의 담당만 다시 실행했다. 42가 된 뒤 통합 검수와 반영 대기까지 중간 개입이 없었다. 시험 스크립트가 원본 보존을 확인하고 임시 원본에만 반영했다. 재현 명령은 `python3 scripts/real_graph_check.py --autonomous`이다.
- `python3 scripts/real_parallel_review_check.py --night`로 예약 시각까지 대기한 후 프로젝트 기억과 완료 조건을 적용했다. 실제 Codex 4회, Claude 2회의 입력·출력 토큰을 기록했고 검증 명령은 별도로 집계했다. 두 모델의 검수 근거가 같은 완료 조건에 남았고, 직접 확인 전에는 반영할 수 없었다. 실제 모델 시험에는 계정 사용량이 든다.
- 변경 전 화면은 임시 폴더의 실제 경로와 별칭이 달라 404가 났다. 경로를 통일한 뒤 실제 Chrome에서 기준 커밋과 작업본의 데스크톱·모바일 캡처가 다른지 확인했다. 비교하지 못한 기준 화면은 사유를 표시한다.
- Chrome의 `workspace_exits_smoke.cjs`에서 기억 저장, 야간 실행, 완료 조건 확인, 직접 반영 및 복원, 분업 자동 시작과 통합 반영 취소 등 7개 시험을 통과했다. 원본 반영 후 직접 고친 파일이 있으면 되돌리기를 거부하는 경우도 별도로 시험했다.
- 실제 계정 한도를 강제로 소진하지 않았다. 한도 신호와 서버 재시작은 모의 실행기로 시험했다. 별도 컴퓨터 제어, 모바일 원격 관리, 실제 청구 금액은 이번 범위에서 제외했다.
- 최종 전체 564개 시험을 926초에 통과했다. 새 옵션을 펼친 화면은 390·768·960·1440px에서 가로 넘침이 없었다. 서버의 진행 중 실행이 0건임을 확인한 뒤 DB를 백업하고 재시작했다. DB 무결성 검사와 홈·신규 화면 스크립트의 HTTP 응답을 확인했다.

## 미확인 질문의 추가 검증 — 2026-12-18

- 실제 야간 작업에서 AI 검수가 질문 세 개를 다시 닫을 수 있는지 물었다. 기존 Chrome 기록에는 각 질문을 처음 여는 과정만 남았다. 자율·야간 모드에서 미확인 사항이 해당 동작에 한정되면 같은 작업본에서 한 번 더 확인하고 같은 단계의 담당에게 결과를 전달한다. AI가 제시한 명령, 주소, 선택자는 실행하지 않는다.
- 실제 Chrome에서 닫힌 답변도 좌표가 남았다. 표시된 글자와 요소의 표시 상태까지 확인한다. 세 질문을 열고 가운데만 닫으면 1번과 3번의 답변만 보였다. 닫기를 막은 대조 화면은 마지막까지 1번이 보였다.
- 이전에 멈춘 작업 기록을 별도 DB에 복사하여 사용자 확인을 입력하기 전 상태부터 재생했다. Chrome 1회와 Codex·Claude 재검수 각 1회 후 사용자 확인을 대신 입력하지 않고 변경 확인 대기에 도달했다. 원본은 변경하지 않았다.
- 별도 반복 시험에서 직접 편집한 파일을 원래 반영 내용으로 되돌려도 Git이 수정 시각 차이로 역패치를 거부하는 경우가 있었다. 파일 내용과 인덱스 보호는 유지하고 역패치 전에 Git의 파일 상태 정보를 새로 읽는다. 수정 시각을 다르게 지정한 회귀 시험을 추가했다.
- 전체 568개 시험, Chrome 작업실 시험 7개, 이전에 실패한 순서의 시험 76개, 순서를 바꾼 82개 시험 두 차례가 모두 통과했다. 실행 중 작업이 없는 상태에서 DB 백업 후 서버를 재시작하고 무결성과 응답을 확인했다.

## 연속 조작과 복사 권한 거부 — 2026-12-18

- Chrome에서 필수 칸을 비웠다가 고쳐 다시 제출했을 때 누적 제출 이벤트가 0회에서 1회로 바뀌었다. 탭 클릭 후 보이는 패널과 팝업을 닫은 뒤의 포커스, 내부 링크 이동과 방문 기록 복귀를 확인했다. 전환을 막은 탭과 Esc를 막은 대화상자는 이전 상태가 그대로 기록됐다.
- 복사 권한을 거부하도록 Clipboard API 쓰기를 모의 시험했다. 대체 안내가 표시되는 경우와 처리하지 않은 오류를 구분했고 macOS 클립보드 변경 횟수가 유지됐다. 실제 OS 권한 창은 시험하지 않았다.
- 실행 중 파일을 바꾼 첫 전체 시험에서 이전 모듈이 새 팝업 판별 코드를 불러오지 못했다. 변경을 마친 뒤 새 프로세스에서 실행한 전체 573개 시험이 949초에 통과했다. Chrome 작업실 시험 8개도 통과했다. 보고서의 오래된 근거 표시와 HTML 문구 처리 시험에는 예시 응답을 사용했다.
- 전체 시험 직후 `python3 scripts/real_parallel_review_check.py --popup`을 실행했다. 임시 저장소의 야간 작업에서 첫 병렬 테스트 후 시험 코드가 팝업 관련 미확인 질문 한 건을 넣었다. Chrome에서 Esc와 닫기 버튼을 각각 사용한 뒤 열기 버튼으로 포커스가 돌아왔다. 이 기록이 검수 입력에 들어갔고 Codex·Claude의 테스트와 검수가 모두 성공했다. 동시 실행은 최대 두 건이었다. 최종 상태는 변경 승인 대기였고 원본 파일은 유지됐다.
- 실행 중 작업 0건 확인 후 DB를 백업하고 로컬 서버를 재시작했다. DB 무결성 검사와 홈 화면 HTTP 200 응답, 서버에서 제공하는 작업실 스크립트와 로컬 파일의 일치를 확인했다.
- 반복 검사 목록을 갱신한 뒤 첫 무작위 순서 시험 87개가 통과했다(시드 220513510, 약 147초).

## 교차 검토 후 자동 수정과 Google Chrome 격리 시험 — 2026-12-18

- 한글 조합 검사를 개발하는 동안 일반 단위 시험은 통과했어도 별도 Chrome 시험이 생략돼 검수 담당에게 전달할 근거가 없었다. 운영체제가 중첩 격리를 거부해 설치된 칸반이 Chrome을 별도로 띄우고 전용 파이프와 로컬 수신 소켓만 격리된 사본에 전달하도록 했다. 여러 시험에서 이전 HTTP 연결이 남아 404가 발생하던 문제는 각 검사에 브라우저 컨텍스트를 따로 할당해 해결했다.
- 모의 검수자와 실제 작업 엔진으로 변경 파일 지적 후 자동 수정과 재검증, 반복 불일치 중단, 예산 부족, 변경하지 않은 파일 지적, 대상 선택을 확인했다. 실제 Google Chrome을 사용한 여섯 번째 시험에서 외부 연결 및 개인 환경 변수 차단, 사본에 쓴 파일 폐기, 두 그룹의 검수 근거와 보고서를 확인했다.
- 별도 실패 시험에서 시험 생략, Chrome이 열리지 않은 경우, 시험 도중 성공 코드로 조기 종료한 경우 모두 실행 환경 확인 대상으로 분류했다. 실제 단언 실패는 검증 실패로 분류했다.
- 독립 복제본에서 이전 한글 조합 개발 결과에 남은 ‘API 키워드’ 오탐을 실제 야간 작업으로 수정했다. 시험 도우미가 수동으로 근거를 넣지 않았다. Google Chrome 컨텍스트 5개를 이용한 12개 시험이 통과했다. 동일한 코드의 시험 결과를 받은 Codex·Claude가 테스트와 검수에서 각각 통과로 판정했고 승인 대기에서 원본이 유지됐다. 별도 라벨 사례 18개도 모두 기대와 일치했다.
- 실제 모델이 서로 반대하는 상황을 의도적으로 유발하지 않았다. 의견 불일치 자체의 재현은 모의 검수자로 검증했다. 특수 시험 실행은 칸반의 Python unittest 모듈에 한정한다.
- 작업 브랜치 전체 579개 시험이 980초에 통과했다. 검수 자동 복구와 Chrome 격리 시험을 포함하는 무작위 순서 93개 시험도 2회 연속 통과했다. 별도 한글 조합 변경은 이 579개에 포함하지 않았다.

## 한글 조합과 검수 자동 복구 통합 — 2026-12-18

- 한글 조합이 끝날 때 Chrome이 보낸 종료 이벤트가 집계에서 빠졌다. CDP로 확정할 때 종료 이벤트의 `isTrusted` 값이 거짓인 경우도 관찰에 포함했다. 입력 중 칸이 잠기거나 포커스가 이동하면 그때까지의 결과를 보존한다.
- 실제 Chrome으로 정상 입력, 확정 직후 값 변경, 검사 비활성화 화면을 대조했다. 앞 두 화면 모두 시작 1회, 갱신 4회, 종료 1회, 조합 중 입력 4회였다. 확정값 불일치는 값을 바꾼 화면에만 표시됐고 비활성화 화면에는 기록이 없었다. 실제 OS 한글 자판은 시험하지 않았다.
- 통합 파일을 별도로 내보내 Chrome 격리 시험 12개와 라벨 사례 18개를 확인했다. 민감한 키와 일반 키워드 구분을 선택기 회귀 시험에도 반영했다. 입력칸의 속성과 이름을 사용하는 방식이라 모든 민감한 칸을 식별할 수는 없다.
- `KANBAN_TEST_IME_CHROME=1 python3 -m unittest discover -s tests -v`로 통합본 전체 591개 시험이 약 1,010초에 모두 통과했다. 변경 파일에 대한 공백 검사도 통과했다.

## 분업 통합 단계의 Chrome 화면 검사와 재배정 — 2026-12-18

- 첫 통합 검수에서 긴 출력이 화면 밖으로 넘치는 문제를 놓쳤다. 재배정 후에는 후속 담당이 작성할 시험이 아직 없다는 이유로 화면 담당이 두 번 반려됐다.
- 화면 검사를 선택한 계획은 통합 명령과 독립 검수 사이에 Google Chrome을 실행한다. 실패한 정적 경로의 담당이 한 명으로 확인되면 자율 실행 한도 안에서 해당 작업과 의존 작업을 다시 실행한다. 검수 지시에 담당 범위와 후속 산출물을 구분했다.
- 실제 Chrome에서 분업 전환 시 검사 설정 유지, 긴 문자열 줄바꿈, HTML 이스케이프, 이전 코드의 시험 기록 구분과 한글 조합 결과 표시를 확인했다.
- Claude가 구현한 재현 페이지의 내용 폭은 두 화면 모두 4,008px였다. 자동 재배정 후 1,440px와 390px 화면에서 각각 화면 폭과 일치했다. Codex가 두 실측값과 가로 넘침 0px를 근거로 승인했다.
- `KANBAN_TEST_IME_CHROME=1 KANBAN_TEST_GRAPH_CHROME=1 python3 -m unittest discover -s tests -v`로 전체 599건이 통과했다. Node 표시 시험 15건과 순서를 섞은 Python 시험 113건을 세 차례 반복해 모두 통과했다.
- 동적 서버 경로나 담당이 모호한 경우 자동 재배정을 보류한다. 실제 OS 한글 키보드 입력과 원격 컴퓨터에서의 자동 수정은 이번에 검증하지 않았다.

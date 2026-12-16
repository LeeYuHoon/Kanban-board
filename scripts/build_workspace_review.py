"""Build the local HTML review from recorded checks and real browser captures."""
import html
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / '.local/workspace-ui-qa'
report = json.loads((QA / 'final/workspace-app-smoke.json').read_text())
unit = (QA / 'codex-unittest.log').read_text()
count = re.search(r'Ran (\d+) tests', unit)
unit_result = f'{count[1]}개 통과' if count and re.search(r'^OK$', unit, re.M) else '검증 진행 중'
screens = [
    ('home', '작업실', '상태 카드로 작업을 필터링하고 프로젝트를 선택합니다. 내가 확인할 일·최근 활동을 보고 새 작업을 엽니다.'),
    ('new-task-modal', '새 작업', '목표·프로젝트·진행 방식·단계별 AI·검증 명령을 정합니다. 준비만 저장하거나 실행할 수 있고, 오른쪽에서 시작 전 요약을 확인합니다.'),
    ('projects', '프로젝트 목록', '프로젝트를 등록·검색합니다. 수집된 작업본과 임시 폴더는 별도로 표시하며 기존 기록은 유지합니다.'),
    ('project_project', '프로젝트 · 작업', '프로젝트에 속한 작업과 집계를 확인합니다. 작업이 많으면 다음 페이지를 이어서 불러옵니다.'),
    ('project_project_method', '프로젝트 · 작업 방식·규칙', '기존 지침을 읽어 차이를 검토하고 공통 규칙을 확정합니다. 기존 AGENTS.md·CLAUDE.md를 자동으로 덮어쓰지 않습니다.'),
    ('project_project_verify', '프로젝트 · 검증 기준', '새 작업에 사용할 검증 명령을 저장합니다. 읽기 쉬운 명령을 먼저 보여 주고 직접 편집은 펼쳐서 사용합니다.'),
    ('task_task', '작업 · 진행', '설계→구현→테스트→검수의 실제 상태를 선형 스테이지로 봅니다. 계획 승인·일시정지·재개·담당 교체를 진행합니다.'),
    ('task_task_chat', '작업 · 대화', '담당에게 직접 지시하고 실행 출력을 확인합니다. AI 응답 완료와 원본 반영 완료를 구분합니다.'),
    ('task_task_review', '작업 · 변경·검증', '변경 파일·코드 차이·검증 근거·독립 검수를 확인합니다. 수정 요청은 구현부터 다시 검증하며, 확인한 결과만 원본에 반영합니다.'),
    ('task_task_runs', '작업 · 실행 이력', '실행별 담당·상태·시간·출력을 확인합니다. 브라우저를 다시 열어도 기록을 조회합니다.'),
    ('task_task_graph', '작업 · 분업·통합', '의존관계와 파일 범위를 가진 하위 작업을 구성하고 개별 결과를 통합합니다.'),
    ('task_task_tools', '작업 · 도구·규칙', '작업에 고정한 규칙과 도구 구성을 확인합니다. 미지원 도구를 호환되는 것으로 처리하지 않습니다.'),
    ('task_task_terminal', '작업 · 터미널', '셸 출력과 입력 권한을 구분합니다. 재연결·입력 권한 인계·명령 전송·중단·종료를 제공합니다.'),
    ('toolbox_active', '도구함 · 사용 중', '등록된 도구와 다음 행동을 확인합니다. 선택한 담당의 호스트·모델·권한 조합에서 설치·연결·대표 과제 검증이 통과해야 사용 준비됨으로 표시합니다.'),
    ('toolbox_recommended', '도구함 · 추천', '탐색 출처와 주기를 정하고 후보를 수집합니다. 후보 분석과 내려받기·검토를 따로 진행합니다.'),
    ('toolbox_trials', '도구함 · 비교 시험', '같은 조건의 기존 버전·후보 버전 시험을 준비하고 결과를 비교합니다.'),
    ('toolbox_updates', '도구함 · 업데이트', '활성 버전과 시험 결과를 확인하고 적용·복구를 관리합니다. 진행 중 작업의 고정 버전은 유지합니다.'),
    ('terminal', '터미널 목록', '작업별 터미널을 찾아 열고 상태와 연결을 확인합니다.'),
    ('archive', '보관함', '보관한 작업을 검색하고 복원합니다. 원본 프로젝트 삭제 기능이 아닙니다.'),
    ('settings_team', '설정 · 기본 팀', '설계·구현·테스트·검수의 도구·모델·추론 노력을 정하고, 테스트·검수 담당을 추가합니다.'),
    ('settings_computers', '설정 · 컴퓨터', '로컬·원격 컴퓨터의 연결과 실행 설정을 관리합니다.'),
    ('settings_integrations', '설정 · 연동', '설치·연동 상태와 실제 지원 범위를 확인합니다.'),
    ('settings_storage', '설정 · 저장 공간', '작업본 크기와 보호 상태를 조회합니다. 작업본 삭제는 현재 지원하지 않습니다.'),
]
data = json.dumps(screens, ensure_ascii=False).replace('</', '<\\/')
test_rows = ''.join('<li class="' + ('pass' if row[0] == 'pass' else 'fail') + '">' + html.escape(row[1]) + '</li>' for row in report['results'])
focused = []
for name in ['workflow', 'quota_handoff', 'execution', 'graph_proposal', 'parallel_review', 'policy', 'collaboration']:
    log = QA / (name + '-codex.log')
    passed = log.exists() and 'PASS:' in log.read_text()
    focused.append(f'<tr><td>{name}</td><td>{"통과" if passed else "결과 확인 필요"}</td></tr>')
document = r'''<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>나의 작업실 · 구현 및 검수 결과</title><style>
:root{color-scheme:dark;--bg:#0b130f;--panel:#132018;--line:#304336;--text:#ecf1e8;--muted:#a9b9ae;--lime:#d8f27e;--blue:#8dd3ea}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.7 system-ui,-apple-system,sans-serif}main{max-width:1420px;margin:auto;padding:38px 28px 80px}h1{font-size:32px;line-height:1.3;margin:12px 0}h2{font-size:22px;margin:0 0 14px}h3{font-size:16px;margin:0 0 6px}p{color:var(--muted);margin:6px 0 14px}a{color:var(--blue)}.eyebrow{color:var(--lime);font-size:12px;letter-spacing:2px}.row{display:flex;gap:12px;align-items:center;flex-wrap:wrap}.button,button,select{font:inherit;color:var(--text);background:#1c2c21;border:1px solid #47604c;border-radius:9px;padding:10px 14px}.button{text-decoration:none}.primary{background:var(--lime);color:#17210e}.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:26px 0}.card,section{border:1px solid var(--line);background:var(--panel);border-radius:14px;padding:22px}.card strong{font-size:25px;display:block;color:var(--lime)}.card small{color:var(--muted)}section{margin:20px 0}.gallery-controls{justify-content:space-between;margin-bottom:16px}label{display:grid;gap:5px;font-size:12px;color:var(--muted)}#page{min-width:290px}figure{margin:0;background:#0a120d;border:1px solid var(--line);border-radius:9px;overflow:hidden}figure img{display:block;width:100%;height:auto}figcaption{padding:20px;border-top:1px solid var(--line)}figcaption p{margin-bottom:0}.two{display:grid;grid-template-columns:1fr 1fr;gap:20px}.two>section{margin:0;min-width:0}table{width:100%;border-collapse:collapse}td,th{padding:9px;border-bottom:1px solid var(--line);text-align:left}li{margin:7px 0;color:var(--muted)}.pass::marker{color:var(--lime)}.fail{color:#ffb095}.details{margin-top:20px}summary{cursor:pointer;color:var(--blue)}code{font-size:12px;overflow-wrap:anywhere}.notice{border-left:3px solid var(--lime);padding-left:16px}.footer{font-size:12px;color:var(--muted);margin-top:28px}button:focus-visible,select:focus-visible,a:focus-visible,summary:focus-visible{outline:2px solid var(--lime);outline-offset:4px}@media(max-width:780px){main{padding:24px 16px}.stats,.two{grid-template-columns:1fr}.gallery-controls>label{width:100%}#page{min-width:0;width:100%}h1{font-size:26px}}@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto}}
</style></head><body><main>
<span class="eyebrow">2026.11.12 · IMPLEMENTATION REVIEW</span>
<h1>나의 작업실 · 실제 화면과 검수 결과</h1>
<p>Codex가 전체 화면을 정리하고, Claude Fable 5.2가 백엔드 구현·테스트·자체 검수를 수행했습니다. 이후 Codex가 통합 동작과 화면을 독립 검수했습니다.</p>
<div class="row"><a class="button primary" href="http://127.0.0.1:31229/#home">실제 작업실 열기 ↗</a><a class="button" href="workspace-ui.html#home">기준 시안 비교</a><a class="button" href="workspace-backend-report.html">Claude 백엔드 보고</a></div>
<div class="stats"><div class="card"><small>화면·동작 통합 검사</small><strong>__BROWSER__</strong><small>실제 HTTP·SQLite + 대역 CLI</small></div><div class="card"><small>Codex 독립 Python 재검증</small><strong>__UNIT__</strong><small>격리된 임시 프로젝트·데이터 사용</small></div><div class="card"><small>화면 크기</small><strong>4개 해상도</strong><small>1366×768 / 1440×900 / 1920×1080 / 2560×1440</small></div></div>
<section><h2>이번에 바로잡은 동작</h2><ul><li>노트북에서는 여백과 카드 높이를 줄이고, 큰 모니터에서는 본문 최대 폭을 1,440px로 제한했습니다.</li><li>새 작업은 넓은 모달에서 입력하고, 헤더·하단 버튼을 유지합니다. 목표 입력은 Enter·Shift+Enter 모두 줄바꿈이며, 실행은 버튼으로 합니다.</li><li>홈의 통계·확인할 일·최근 활동을 실제 상태에 연결했습니다. 빠르게 필터를 바꿔도 이전 응답이 현재 화면을 덮지 않습니다.</li><li>프로젝트 7개와 작업본 305개·임시 폴더 31개를 구분했습니다. 추정해서 연결한 원본은 ‘원본 추정’으로 표시합니다.</li><li>변경 확인에서 수정 요청을 보내면 구현→검증 명령→AI 테스트→검수를 다시 거칩니다. 이전 검증값으로 반영할 수 없습니다.</li><li>서버의 동시 연결 대기열을 확장해 초기 JavaScript 파일 로딩 중 연결이 끊기던 문제를 수정했습니다.</li></ul></section>
<section><div class="row gallery-controls"><div><h2>페이지별 실제 화면</h2><p>격리 QA 데이터로 실행한 앱의 캡처입니다. 시안 이미지가 아닙니다.</p></div><label>화면 크기<select id="size"><option>1366x768</option><option>1440x900</option><option>1920x1080</option><option>2560x1440</option></select></label><label>페이지<select id="page"></select></label></div><figure><a id="image-link" target="_blank"><img id="preview" alt=""></a><figcaption><h3 id="screen-title"></h3><p id="screen-description"></p></figcaption></figure><p class="footer">이미지를 누르면 원본 크기로 볼 수 있습니다. 화면 설명은 캡처 아래에 별도로 표시합니다. QA 모델·프로젝트 이름은 시험용입니다.</p></section>
<div class="two"><section><h2>검증 근거</h2><p>브라우저 통합 __PASS__개 통과, __FAIL__개 실패. Python 독립 재검증: __UNIT__.</p><table><thead><tr><th>집중 검사</th><th>결과</th></tr></thead><tbody>__FOCUSED__</tbody></table><details class="details"><summary>통합 검사 항목 펼치기</summary><ul>__TESTS__</ul></details><p class="footer"><a href="../.local/workspace-ui-qa/final/workspace-app-smoke.json">브라우저 결과 JSON</a> · <a href="../.local/workspace-ui-qa/codex-unittest.log">Codex Python 로그</a> · <a href="../.local/workspace-ui-qa/backend-unittest.log">Claude Python 로그</a></p></section>
<section><h2>실제 모델과 지원 범위</h2><p>Claude는 실제 Ollama <b>qwen3:4b</b>로 수정 요청을 포함한 전체 흐름을 실행했습니다. 준비→설계→승인→구현→검증→테스트→검수→수정→재검증→반영의 체크 10개가 통과했습니다. Codex는 해당 실행 기록과 격리 프로젝트 검사 결과를 확인했습니다.</p><p><a href="../.local/real-full-flow-check-ollama-revise.json">실제 로컬 모델 실행 근거</a></p><ul><li>이번 추가 수정 요청 흐름의 Claude·Codex 실제 CLI 실행은 별도로 재검증하지 않았습니다. 브라우저 검사는 대역 CLI를 사용합니다.</li><li>실물 원격 Mac의 수정 요청 전달·절전 복귀·재부팅 후 동작은 아직 미검증입니다.</li><li>저장 공간의 작업본 삭제는 미지원이며, 조회·보호 상태만 제공합니다.</li><li>외부 네트워크·자격증명을 요구하는 MCP와 실행 훅이 있는 플러그인은 현재 지원 범위 밖입니다.</li></ul><p class="notice">서버를 재시작했고 기존 카드 1,227개·수집 기록 1,264개·협업 작업 1개를 보존했습니다. 기존 작업은 변경 확인 대기 상태로 유지했으며 원본 반영·커밋·푸시를 실행하지 않았습니다.</p></section></div>
<p class="footer">기록 기준: 2026-11-12 · 검증 산출물은 이 저장소의 .local/workspace-ui-qa에 있습니다. 이 문서의 선택 메뉴는 캡처를 바꾸는 보기 기능이며 실제 앱 설정을 변경하지 않습니다.</p>
</main><script>
const screens=__SCREENS__;
const page=document.getElementById('page'),size=document.getElementById('size');
for(const [value,label] of screens){const o=document.createElement('option');o.value=value;o.textContent=label;page.append(o);}
function show(){const current=screens.find(s=>s[0]===page.value);const src='../.local/workspace-ui-qa/final/'+size.value+'/'+current[0]+'.png';document.getElementById('preview').src=src;document.getElementById('preview').alt=current[1]+' · '+size.value;document.getElementById('image-link').href=src;document.getElementById('screen-title').textContent=current[1];document.getElementById('screen-description').textContent=current[2];}
page.addEventListener('change',show);size.addEventListener('change',show);show();
</script></body></html>'''
for key, value in {'__BROWSER__': f"{report['passed']} / {report['passed'] + report['failed']} 통과", '__UNIT__': unit_result, '__PASS__': str(report['passed']), '__FAIL__': str(report['failed']), '__FOCUSED__': ''.join(focused), '__TESTS__': test_rows, '__SCREENS__': data}.items():
    document = document.replace(key, value)
(ROOT / 'docs/workspace-implementation-review.html').write_text(document)
print('docs/workspace-implementation-review.html')

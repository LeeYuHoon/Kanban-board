"""Render captured UI checks into a local, reproducible HTML review."""
import html
import json
import re
from pathlib import Path

root = Path(__file__).resolve().parents[1]
qa = root / '.local/workspace-common-rules-ui'
result = json.loads((qa / 'report.json').read_text())
e = html.escape
rows = ''.join('<li><b>' + ('통과' if r['passed'] else '실패') + '</b> ' + e(r['name']) + '</li>' for r in result['results'])
proof = []
for name, title in [('real-mixed-flow-check', '실제 Claude·Codex 협업'), ('real-guard-check', '실제 읽기 전용 제약')]:
    source = root / '.local/workspace-ui-qa' / (name + '-codex.json')
    if source.exists():
        data = json.loads(source.read_text())
        proof.append('<li><b>' + ('통과' if data.get('passed') else '확인 필요') + '</b> ' + title +
                     ' · <a href="../.local/workspace-ui-qa/' + source.name + '">Codex 재실행 근거</a></li>')
unit = root / '.local/workspace-ui-qa/codex-unittest-task2.log'
if unit.exists():
    text = unit.read_text()
    count = re.search(r'Ran (\d+) tests', text)
    if count and re.search(r'^OK$', text, re.M):
        proof.append('<li><b>통과</b> Python 전체 ' + count[1] + '개 · <a href="../.local/workspace-ui-qa/codex-unittest-task2.log">독립 검사 로그</a></li>')
app_log = root / '.local/workspace-ui-qa/workspace-app-task2.log'
if app_log.exists() and '36 passed, 0 failed' in app_log.read_text():
    proof.append('<li><b>통과</b> 전체 앱 화면·동작 36개 · <a href="../.local/workspace-ui-qa/workspace-app-task2.log">회귀 검사 로그</a></li>')
restart = root / '.local/workspace-ui-qa/post-rules-restart.json'
if restart.exists() and json.loads(restart.read_text()).get('preserved'):
    proof.append('<li><b>반영 완료</b> 앱 재시작 후 기존 실행 기록과 반영 승인 대기 상태 보존 · <a href="../.local/workspace-ui-qa/post-rules-restart.json">확인 기록</a></li>')
proof_html = '<section><h2>Codex 독립 재검증</h2><ul>' + ''.join(proof) + '</ul><p>실제 모델 검증은 임시 Git 프로젝트에서 수행합니다. 규칙 v1 고정 → 프로젝트 v2 승인 → 담당 전환 → 수정·재검증 → 반영을 확인합니다. Claude는 실행 출력의 모델명을 기록했고, Codex는 실행 출력에 모델명이 없어 CLI 목록의 기본 모델 표시만 기록했습니다.</p></section>' if proof else ''
document = '''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>공통 규칙 · 화면 검수</title><style>
:root{color-scheme:dark}*{box-sizing:border-box}body{margin:0;background:#0b130f;color:#edf2e9;font:15px/1.7 system-ui,sans-serif}main{max-width:1320px;margin:auto;padding:36px 28px 70px}h1{font-size:30px;line-height:1.3}h2{font-size:20px}p,small{color:#a7b7ac}a{color:#8dd3ea}.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}.card,section{background:#132018;border:1px solid #304336;border-radius:14px;padding:22px;margin-bottom:20px}.card b{display:block;color:#d8f27e;font-size:21px}li{margin:10px 0}li b{color:#d8f27e;margin-right:12px}select{font:inherit;background:#1b2b20;color:inherit;padding:8px;border:1px solid #47604c;border-radius:8px}img{display:block;width:100%;height:auto;margin-top:18px;border:1px solid #304336;border-radius:10px}label{display:inline-flex;gap:12px;align-items:center}code{overflow-wrap:anywhere}@media(max-width:800px){.cards{grid-template-columns:1fr}main{padding:20px}}
</style><main><small>나의 작업실 / CODEX 화면 검수</small><h1>같은 작업은 같은 규칙으로.</h1>
<p>작업에 고정한 규칙과 프로젝트 최신 규칙을 구분하고, 담당이 바뀐 뒤에도 전달 기록을 확인합니다.</p>
<div class="cards"><div class="card"><small>화면·API 통합 검사</small><b>COUNT개 통과</b><small>실제 서버 + 격리된 임시 프로젝트</small></div><div class="card"><small>PC 화면 확인</small><b>1366 · 1440 · 2560</b><small>가로 넘침 검사와 화면 캡처</small></div><div class="card"><small>실제 모델 실행</small><b>별도 검증</b><small>아래 화면 검사는 대역 CLI를 사용합니다.</small></div></div>
<section><h2>화면에서 확인할 수 있는 것</h2><ul><li>작업은 고정한 v1을 유지하고, 새 작업에는 프로젝트 최신 v2를 적용합니다.</li><li>규칙 본문 전달·승인 계획·작업본 연결을 실행별로 확인합니다.</li><li>누락된 전달 기록은 미확인, 불일치는 확인 필요로 표시합니다.</li><li>프로그램이 검사하는 제약과 AI에게 전달하는 자연어 지침을 구분합니다.</li></ul><p>전달 기록은 모든 업무 규칙의 자동 준수를 증명하지 않습니다. 조회 시각을 표시하며 새 실행 후 새로고침할 수 있습니다.</p></section>
<section><h2>실제 화면</h2><label>화면 폭 <select id="width"><option>1366</option><option selected>1440</option><option>2560</option></select></label> <label>캡처 <select id="kind"><option value="viewport" selected>현재 화면</option><option value="full">전체 페이지</option></select></label><img id="shot" alt="작업에 고정한 규칙과 실행별 전달 근거"></section>
<section><h2>Codex 통합 검사</h2><ul>ROWS</ul><p>별도 기존 정책 검사도 원본 보존·승인·도구 호환성·화면 크기별 동작을 확인합니다.</p><a href="../.local/workspace-common-rules-ui/report.json">검사 결과 JSON</a> · <a href="../.local/workspace-common-rules-ui/evidence.json">격리 실행 근거 JSON</a> · <a href="../.local/workspace-common-rules-ui/policy-smoke.log">기존 정책 회귀 검사</a></section>
<p><a href="workspace-implementation-review.html">전체 페이지 검수 보고</a> · <a href="workspace-common-rules-report.html">Claude 백엔드·실제 모델 검증 보고</a> · <a href="http://127.0.0.1:31229/">나의 작업실 열기</a></p></main><script>
const width=document.querySelector('#width'),kind=document.querySelector('#kind');function update(){document.querySelector('#shot').src='../.local/workspace-common-rules-ui/task-rules-'+(kind.value==='viewport'?'viewport-':'')+width.value+'.png'}width.onchange=kind.onchange=update;update();
</script></html>'''.replace('COUNT', str(result['passed'])).replace('ROWS', rows)
document = document.replace('<section><h2>화면에서 확인할 수 있는 것</h2>', proof_html + '<section><h2>화면에서 확인할 수 있는 것</h2>')
(root / 'docs/workspace-common-rules-ui-review.html').write_text(document)
print('docs/workspace-common-rules-ui-review.html')

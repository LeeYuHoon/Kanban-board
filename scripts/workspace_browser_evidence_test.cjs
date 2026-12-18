'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const context = vm.createContext({});
for (const file of ['workspace-automation.js', 'workspace-controls.js']) {
  const filename = `${__dirname}/../web/${file}`;
  vm.runInContext(fs.readFileSync(filename, 'utf8'), context, {filename});
}
// Top-level const bindings are visible inside the context, not as properties on it.
const WorkspaceAutomation = vm.runInContext('WorkspaceAutomation', context);
const WorkspaceControls = vm.runInContext('WorkspaceControls', context);
assert.equal(typeof WorkspaceAutomation.imeView, 'function');
assert.equal(typeof WorkspaceControls.chromeSuiteView, 'function');

const entities = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'};
const esc = value => String(value).replace(/[&<>"']/g, ch => entities[ch]);

let passed = 0;
const secret = '입력원문비공개';
const counts = {compositionstart: 1, compositionupdate: 3, compositionend: 1, composingInputs: 2};
const observed = {status: 'observed', ...counts};
const imeCases = [
  [{...observed, steps: [true, true], committed: true}, '관찰 결과', '단계별 값 일치 → 일치', '확정값 일치'],
  [{...observed, steps: [true, false], committed: false}, '관찰 결과', '단계별 값 일치 → 불일치', '확정값 불일치'],
  [{...observed, steps: [secret], committed: secret}, '관찰 결과', '단계별 값 확인 불가', '확정값 확인 불가'],
  [{...counts, status: 'interrupted', compositionend: 0, steps: [true]}, '중단(입력 대상 변경)', '끝 0회', '단계별 값 일치'],
  [{status: 'no_target'}, '미실행(적합한 빈 칸 없음)'],
  [{status: 'budget'}, '미실행(시간 부족)'],
  [{status: 'timeout'}, '확인 미완료(시간 초과)'],
  [{status: 'error'}, '확인 미완료(실행 오류)'],
  [{status: 'skipped'}, '미실행(기존 검사 문제)'],
];

for (const [record, label, ...expected] of imeCases) {
  const p = {ime: {...record, value: secret, text: secret, input: secret, raw: secret}};
  const html = WorkspaceAutomation.imeView(p, esc);
  assert.ok(html.includes(`<summary>한글 조합 · ${label}</summary>`), label);
  assert.ok(!html.includes(secret), `${label} 입력 원문 노출`);
  for (const part of expected) assert.ok(html.includes(part), part);
  if (record.status === 'observed') {
    assert.match(html, /시작 1회 · 갱신 3회 · 끝 1회 · 조합 중 입력 2회/);
  } else {
    assert.doesNotMatch(html, /확정값/);
  }
  passed++;
}
assert.equal(WorkspaceAutomation.imeView({}, esc), '');
passed++;

const longLine = 'x'.repeat(300);
const output = `</pre><script>alert("시험")</script>&\n${longLine}`;
const escaped = `&lt;/pre&gt;&lt;script&gt;alert(&quot;시험&quot;)&lt;/script&gt;&amp;\n${longLine}`;
for (const [digest, stale] of [['current', false], ['previous', true]]) {
  const state = {verified_digest: 'current', validation_result: {digest, chrome_suite: output}};
  const html = WorkspaceControls.chromeSuiteView(state, esc);
  assert.match(html, /<summary>Google Chrome 격리 시험/);
  assert.equal(html.includes('이전 코드의 기록'), stale);
  assert.equal(html.includes('현재 검증 아님'), stale);
  assert.doesNotMatch(html, /<script\b|\sstyle\s*=/i);
  assert.ok(html.includes(`<pre class="feedback-text">${escaped}</pre>`), digest);
  passed++;
}
for (const state of [{}, {validation_result: {}}, {validation_result: {chrome_suite: '  \n'}}]) {
  assert.equal(WorkspaceControls.chromeSuiteView(state, esc), '');
  passed++;
}

assert.equal(passed, 15);
console.log(`작업실 브라우저 근거 표시 시험 ${passed}건 통과`);

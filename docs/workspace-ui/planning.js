'use strict';
// P1 interactive examples. State stays in the preview tab; no production calls.
function previewPolicy(id) {
  state.policies ??= {};
  return state.policies[id] ??= {version:1, imported:false, conflict:false, resolution:'프로젝트 규칙 우선', missing:false, delegated:false, update:'current', trial:'waiting'};
}
function previewReady(id) { const p=previewPolicy(id); return !p.conflict&&(!p.missing||p.delegated)&&p.update!=='failed'; }
function planningButton(label,action,id,extra='') { return `<button type="button" class="quiet small" data-planning="${action}" data-project="${esc(id)}" ${extra}>${label}</button>`; }
function methodPage(project) {
 const p=previewPolicy(project.id);
 return heading('프로젝트 작업 방식',`${esc(project.name)} · 규칙과 도구 구성을 새 작업에 적용합니다.`,link('project/'+project.id,'프로젝트로','text-link'))+`
 <div class="callout">화면 예시 · 파일을 읽거나 덮어쓰지 않습니다. 이미 시작한 작업의 구성은 유지됩니다.</div>
 <div class="planning-grid"><section class="panel"><h2>공통 규칙 <span class="badge">v${p.version}</span></h2><p>한국어로 응답 · 변경 전 테스트 · 원본 반영 전 확인</p><h3>가져올 규칙 원본</h3><ul class="planning-sources"><li><code>AGENTS.md</code> · 프로젝트 · 테스트 필수</li><li><code>CLAUDE.md</code> · 프로젝트 · 작은 변경은 테스트 생략</li><li><code>docs/domain.md</code> · 상품 가격·재고 정책</li><li><code>.env</code> · 제외 · 시크릿 내용 수집 안 함</li></ul>${planningButton('규칙 가져오기 예시','import',project.id)}<p class="muted">원본 유지 → 통합 초안 확인 → 충돌 해결 → 예시 버전 고정</p></section>
 <section class="panel" aria-live="polite"><h2>${p.conflict?'규칙 충돌 · 확인 필요':p.imported?'통합 초안 승인됨':'현재 적용 규칙'}</h2>${p.conflict?`<div class="planning-diff"><p>AGENTS.md: 모든 코드 변경은 관련 테스트 실행</p><p>CLAUDE.md: 작은 변경은 테스트 생략 가능</p></div><label class="field">해결 기준<select id="rule-resolution"><option>프로젝트 규칙 우선</option><option>항상 관련 테스트 실행</option></select></label>${planningButton('충돌 해결 · 초안 승인','resolve',project.id)}`:`<p>${esc(p.resolution)}</p><p>공통 본문 v${p.version} · Claude / Codex / 로컬 모델에 같은 본문 전달 예정</p><p class="muted">실제 참조 수집·해시 검증·CLI 주입은 P2 구현 대상입니다.</p>`}</section></div>
 <section class="panel section"><h2>실행 준비</h2><p>${previewReady(project.id)?'준비 완료 · 새 작업에 이 구성을 사용합니다.':'확인 필요 · 충돌 또는 도구 문제를 해결해 주세요.'}</p><div class="actions">${link('toolbox/'+project.id,'도구함에서 구성 확인','button quiet')}${planningButton('이 프로젝트에서 새 작업','new',project.id)}</div></section>`;
}
function toolboxPage() {
 const id=route().id||state.homeProject||state.projects[0].id, projectInfo=project(id),p=previewPolicy(id),tab=state.toolboxTab||'active';
 const tabs=[['active','사용 중'],['recommended','추천'],['trial','비교 시험'],['updates','업데이트']];
 let body='';
 if(tab==='active')body=`<h2>현재 도구 구성</h2><div class="planning-grid"><article class="panel"><h3>Claude Code · 계획</h3><p>사용 가능 · 공통 규칙 v${p.version}</p></article><article class="panel"><h3>Codex · 구현·브라우저 검증</h3><p>${p.delegated?'위임받음 · 로컬 모델의 브라우저 검증 담당':'사용 가능 · 프로젝트 작업본'}</p></article><article class="panel"><h3>Ollama · 문서 요약</h3><p>미지원 · 이 예시의 로컬 호스트는 브라우저 MCP를 지원하지 않습니다.</p>${planningButton('브라우저 도구 부족 상황 보기','missing',id)}</article></div>${p.missing?`<div class="callout"><h3>${p.delegated?'위임 준비 완료':'도구 부족 · 실행 대기'}</h3><p>목표와 규칙 v${p.version}을 유지하고 브라우저 검증만 Codex에 위임합니다.</p>${planningButton('Codex에 검증 위임','delegate',id,p.delegated?'disabled':'')}</div>`:''}`;
 if(tab==='recommended')body=`<h2>추천 도구 · 아직 적용되지 않음</h2><article class="panel"><h3>브라우저 접근성 검사 스킬</h3><p>상품 옵션과 구매 버튼의 키보드 조작 검증에 적합합니다.</p><p>출처: 예시 팀 카탈로그 · 프로젝트 읽기 / 브라우저 조작 · 외부 전송 없음</p>${planningButton('비교 시험에 추가','queue',id)}</article><article class="panel section"><h3>원격 DB 플러그인</h3><p>미지원 · 연결 권한 미설정. 설치하거나 활성화하지 않습니다.</p></article>`;
 if(tab==='trial')body=`<h2>비교 시험</h2><article class="panel" aria-live="polite"><h3>상품 옵션 키보드 탐색 · 동일 과제</h3><p>상태: ${p.trial==='passed'?'시험 완료':p.trial==='queued'?'대기 · 시험 목록에 추가됨':'대기 · 추천 도구 선택 가능'}</p><p>예시 예산: 2회 · 최대 5분 · 원본 반영 없음</p>${p.trial==='passed'?'<p>기본 구성 8/10 · 후보 구성 10/10 · 소요 42초 → 48초</p><p>추천: 접근성 검증에만 사용. 자동 적용되지 않습니다.</p>':planningButton('예시 비교 시험 실행','trial',id)}</article>`;
 if(tab==='updates')body=`<h2>업데이트와 복구</h2><article class="panel" aria-live="polite"><h3>접근성 검사 스킬 · 1.2 → 1.3</h3><p>현재: ${p.update==='restored'?'1.2 · 복구 완료':p.update==='failed'?'1.3 후보 · 검증 실패, 적용 보류':'1.2 · 안정 버전'}</p><p>변경: 포커스 검사 추가 · 권한 변화 없음 · 이전 구성 보관</p>${p.update==='failed'?`<div class="callout">호스트 연결 검사 실패 · 새 작업 실행 보류</div>${planningButton('이전 버전 1.2로 복구','restore',id)}`:planningButton('업데이트 검증 · 실패 예시','update',id)}<p class="muted">실제 설치·비교 평가·복구 기능은 이후 단계에서 연결합니다.</p></article>`;
 return heading('도구함',`${esc(projectInfo.name)} · 예시 도구와 지원 상태`,link('method/'+id,'프로젝트 작업 방식','text-link'))+`<label class="field">프로젝트<select data-toolbox-project>${projectOptions(id)}</select></label><div class="planning-tabs" role="group" aria-label="도구함 보기">${tabs.map(([key,label])=>planningButton(label,'tab',id,`data-tab="${key}" aria-pressed="${key===tab}"`)).join('')}</div>${body}`;
}
function renderPreflight(form) {
 const host=form.querySelector('#preflight');if(!host)return;
 const id=form.elements.project.value;
 if(!id){host.innerHTML='<h2>4. 규칙·도구·실행 준비</h2><p>프로젝트를 선택하면 적용 구성을 확인할 수 있습니다.</p>';return;}
 const p=previewPolicy(id);
 const content=`<h2>4. 규칙·도구·실행 준비</h2><p aria-live="polite">${previewReady(id)?'준비 완료':'확인 필요 · 시작할 수 없음'}</p><ul><li>적용 규칙: 공통 본문 v${p.version} · ${p.conflict?'충돌 미해결':esc(p.resolution)}</li><li>도구 구성: Claude / Codex / Ollama · ${p.missing?(p.delegated?'브라우저 검증 Codex 위임':'브라우저 도구 부족'):'지원 상태 확인됨 (예시)'}</li><li>업데이트: ${p.update==='failed'?'검증 실패 · 복구 필요':p.update==='restored'?'이전 버전 복구 완료':'안정 버전'}</li></ul><p class="muted">작업 시작 시 구성을 고정합니다. 실제 CLI 준비 상태를 검사하지 않는 화면 예시입니다.</p>${planningButton('규칙·도구 구성 확인','configure',id)}`;
 if(host.innerHTML!==content)host.innerHTML=content;
 form.querySelector('button[type="submit"]').disabled=!previewReady(id);
}
document.addEventListener('change',e=>{if(e.target.matches('[data-toolbox-project]'))navigate('toolbox/'+e.target.value);});
document.addEventListener('click',e=>{
 const b=e.target.closest('[data-planning]');if(!b)return;
 const id=b.dataset.project,p=previewPolicy(id),a=b.dataset.planning;
 if(a==='new'){openNewTask(id);return;}
 if(a==='configure'){const f=$('#new-form');state.draft={...Object.fromEntries(new FormData(f)),roles:readRoles(f)};save();closeModal(true);navigate('method/'+id);return;}
 if(a==='import'){p.imported=true;p.conflict=true;}
 if(a==='resolve'){p.conflict=false;p.resolution=$('#rule-resolution').value;p.version++;}
 if(a==='missing'){p.missing=true;p.delegated=false;}
 if(a==='delegate')p.delegated=true;
 if(a==='queue'){p.trial='queued';state.toolboxTab='trial';}
 if(a==='trial')p.trial='passed';
 if(a==='update')p.update='failed';
 if(a==='restore')p.update='restored';
 if(a==='tab')state.toolboxTab=b.dataset.tab;
 save();render();
 const target=$(`[data-planning="${a==='import'?'resolve':a==='update'?'restore':a==='missing'?'delegate':a}"]`);if(target&&!target.disabled)target.focus();else $('#content').focus();
});

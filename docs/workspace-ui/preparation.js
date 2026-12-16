const preparationExamples={
 ui:{goal:'테스트·검수 담당 카드의 제거 버튼을 오른쪽 상단으로 옮겨줘.',scope:'화면 배치만 변경 · AI 작업 조율은 설계 담당이 겸임',facts:['예시 근거: 담당 카드 마크업','반응형 스타일','기존 추가·제거 동작'],roles:[
 ['프론트엔드','필수 · UI 판단 겸임','버튼 위치와 반응형 배치가 바뀝니다. 별도 UX 재설계 없이 기존 화면 규칙을 적용할 수 있습니다.','제거 버튼을 카드 오른쪽 상단에 배치하고 입력칸 너비 유지','컴포넌트·스타일 변경','작은 화면에서 겹침 없음, 기존·추가 담당 입력칸 너비 일치','설계 → 구현','담당 카드·반응형 스타일'],
 ['QA','검증 담당 겸임','배치 변경으로 선택칸이나 버튼 동작이 가려질 수 있습니다.','여러 화면 크기에서 배치와 제거 동작 확인','화면 확인 결과·회귀 기록','담당 제거·선택값 유지·가로 넘침 없음 확인','설계 → 테스트·검수','담당 카드의 표시·조작 검증']],excluded:['디자이너 별도 배정 없음: 위치가 명확하고 기존 디자인 규칙 적용으로 충분','백엔드·DBA 제외: API와 데이터 구조 변경 없음','DevOps·보안 제외: 배포 구조나 권한 변경 없음'],order:'완료 조건 정리 → 프론트 수정 → QA 확인 → 기존 검수 → 반영 확인',decision:'전문 역할 2개, UI 판단은 프론트가 겸임. 별도 PM·디자이너 실행을 늘리지 않습니다.',unknown:'화면 기준이 명확하므로 직군 선택 질문 없이 진행합니다.'},
 feature:{goal:'프로젝트에 팀원을 초대하고 관리자·멤버 권한을 나눠줘.',scope:'사용자 흐름 + API + 저장 구조 + 권한 경계',facts:['예시 근거: 기존 프로젝트·회원 데이터','로그인·권한 검사 위치','초대 화면·API 부재'],roles:[
 ['제품·UX 디자이너','필수','초대 대기·만료·중복·권한 부족 상태와 사용자 흐름이 새로 생깁니다.','초대부터 참여까지의 흐름과 실패 상태 정의','화면 흐름·상태별 UI 명세','대기·성공·만료·거절 상황에서 다음 행동이 명확','설계 → 구현 화면 확인','초대·참여·권한 설정 흐름'],
 ['프론트엔드','필수','초대·멤버 목록·권한 변경 화면을 구현해야 합니다.','합의된 API에 맞춰 화면과 상태 처리 구현','컴포넌트·API 연동','권한별 조작·오류·로딩 상태가 명세와 일치','설계 → 구현','팀 관리 화면'],
 ['백엔드','필수 · DB 설계 겸임','초대 상태 저장과 역할별 서버 권한 검사가 필요합니다. 단순 스키마는 함께 담당합니다.','초대 수명주기와 권한을 서버에서 일관되게 처리','API·스키마 변경·마이그레이션','중복 초대·만료·권한 없는 변경을 정의한 규칙대로 처리','설계 → 구현','초대 API·권한 검사·관련 테이블'],
 ['보안 검토','필수 검토 역할','초대 토큰과 관리자 권한이 다른 프로젝트 접근에 영향을 줄 수 있습니다.','토큰 재사용·권한 상승·프로젝트 간 접근 경계 검토','위협 사례·검수 근거','정의된 비허용 접근이 실제 검증에서 거부됨','설계 → 검수','권한·초대 토큰 경계'],
 ['QA','필수','화면·API·데이터 상태가 연결되어 회귀 가능성이 있습니다.','초대·참여·만료·권한 변경 시나리오 검증','통합 테스트·회귀 결과','합의된 권한 행렬과 초대 시나리오 통과','설계 → 테스트·검수','기능 전체의 완료 조건']],excluded:['DBA 별도 배정 보류: 초기 스키마는 백엔드가 담당. 대규모 데이터 이관이 확인되면 추가','DevOps 제외: 기존 배포 구조를 그대로 사용한다는 예시 가정','PM 기능은 조율자가 수행하며 별도 구현 작업자로 세지 않음'],order:'권한·초대 정책 확정 → UX·API·스키마 계약 → 프론트/백엔드 범위를 나눠 구현 → 통합 테스트 → 보안·N명 검수',decision:'전문 역할 5개를 5개 AI 동시 실행으로 고정하지 않습니다. 설계·보안 검토는 필요한 시점에 호출하고 구현 범위만 병렬화합니다.',unknown:'초대 전달 방식이나 관리자 권한 범위가 기존 규칙에 없으면 그 요구사항만 확인합니다. 직군 선정은 AI가 처리합니다.'},
 db:{goal:'프로젝트 목록 조회가 느려. 병목을 찾아 개선해줘.',scope:'먼저 원인 진단 · 측정 전 인덱스 추가를 확정하지 않음',facts:['예시 근거: 조회 API 경로','관련 SQL·스키마','재현 가능한 성능 측정 환경'],roles:[
 ['백엔드','필수','API에서 반복 조회·직렬 호출·불필요한 계산이 생길 수 있습니다.','동일 조건에서 지연을 재현하고 병목 구간 분리','측정 결과·원인·수정 코드','진단한 병목 개선, 응답 내용과 권한 동작 유지','작업 준비 → 설계 → 구현','목록 API와 조회 경로'],
 ['DB 성능 담당','조건부 → DB 병목 확인 시 구현','쿼리 계획과 인덱스가 원인인지 전문적으로 확인할 필요가 있습니다.','실행 계획·데이터 분포를 확인하고 필요한 변경만 제안','쿼리·인덱스 분석, 필요 시 마이그레이션·복구 계획','측정 근거가 있는 개선, 쓰기 비용·잠금 영향 확인','진단·설계 → 필요한 경우 구현','관련 쿼리·인덱스'],
 ['QA','필수','빠르게 보이더라도 결과 누락이나 조건별 회귀가 없어야 합니다.','개선 전후를 같은 데이터·조건에서 비교','성능 비교·정확성·회귀 결과','합의된 지연 목표 충족, 결과 동일성·회귀 검증','설계 → 테스트·검수','비교 측정과 기능 검증']],excluded:['프론트·디자이너 제외: 화면 변경 근거가 아직 없음. 렌더링 병목이 확인되면 재구성','DevOps 추가 조건: 운영 자원·연결 풀·배포 설정이 원인일 때','DBA 운영 변경은 실제 운영 영향과 실행 권한이 확인된 범위에서 별도 계획'],order:'기준 성능 측정 → API/DB 병목 구분 → 필요한 전문 역할 확정 → 수정 → 동일 조건 재측정 → 회귀 검수',decision:'원인을 모르면 모든 직군을 호출하지 않습니다. 먼저 진단하고, 확인된 병목에 맞춰 역할을 추가·축소합니다.',unknown:'목표 응답 시간은 측정 환경과 사용자 기대를 바탕으로 확정합니다. 수치를 임의로 성공 기준으로 만들지 않습니다.'}
};

let preparationScenario = 'feature';
let preparationBusy = false;
let preparationTimer;
function preparationToolExample(stage){
  const examples={
    plan:[['디자인 지침 스킬','기존 UI 규칙과 상태별 설계 기준 확인','등록·검증 후 사용']],
    code:[['기본 파일 도구','담당 범위의 코드 읽기·편집','기본 기능'],['프로젝트 구현 스킬','기존 코드 구조와 구현 규칙 적용','등록·검증 후 사용']],
    test:[['검증 명령','완료 조건과 회귀 테스트 확인','기본 기능'],['브라우저 검증 도구','화면·사용자 동작 확인이 필요한 경우','연결·검증 확인']],
    review:[['코드 검토 스킬','변경 내용과 권한 경계 검토','등록·검증 후 사용']]
  };
  return `<section class="prep-card-tools"><h4>사용할 도구 <small>구성 예시</small></h4>${examples[stage].map(([name,purpose,status])=>`<div class="prep-tool-item"><div><strong>${esc(name)}</strong>${badge(status)}</div><p>${esc(purpose)}</p></div>`).join('')}</section>`;
}
function preparationPage(id) {
  const t = state.tasks.find(item => item.id === id);
  const sample = preparationExamples[t?.preparation?.scenario || preparationScenario];
  const team = t?.roles || state.team;
  const title = t?.title || '팀원 초대와 권한 관리';
  return heading('AI 작업 준비', '필요한 직군, 필요한 이유, 달성할 목표까지 AI가 정리합니다.', link('home','작업실로','text-link')) +
    `<div class="row">${badge('화면 예시 · 실제 AI 분석 아님','amber')}<span class="muted">${t ? esc(title) : '자동 구성 흐름 미리보기'}</span></div>
    <section class="prep-hero"><span class="prep-eyebrow">BEFORE WE BUILD · 준비 ${t?.preparation ? '기록' : '단계'}</span><h2>${preparationBusy ? '목표에 맞는 팀을 구성하고 있어요' : '이 작업에 필요한 전문 역할을 정리했어요'}</h2><p>${esc(t?.goal || sample.goal)}</p><div class="prep-flow"><span class="current">01 AI 작업 준비</span><span>02 역할별 설계</span><span>03 계획 확인</span><span>04 구현</span><span>05 테스트·검수</span></div></section>
    ${!t ? `<div class="prep-actions"><span class="muted">목표에 따른 구성 예시</span><div class="prep-scenarios">${[['ui','화면 수정'],['feature','신규 기능'],['db','성능 개선']].map(([key,label])=>`<button data-prep-scenario="${key}" aria-pressed="${preparationScenario===key}" ${preparationBusy?'disabled':''}>${label}</button>`).join('')}</div></div>` : '<p class="notice-line">입력한 목표에 대한 실제 분석은 아직 연결되지 않았습니다. 아래는 선택된 구성 예시입니다.</p>'}
    ${preparationBusy ? `<section class="panel prep-loading" role="status"><span class="prep-orbit" aria-hidden="true"></span><h2>프로젝트 맥락 → 역할 → 완료 조건</h2><p>준비 과정의 화면 전환 예시입니다. 실제 파일을 읽거나 AI를 실행하지 않습니다.</p></section>` : `<div class="prep-layout"><div><div class="section-title"><h2>필요한 역할 <span class="muted">${sample.roles.length}</span></h2>${badge('AI 자동 구성','green')}</div><p class="muted">${esc(sample.scope)}</p><div class="prep-grid">${sample.roles.map((r,i)=>{
      const stage = r[0]==='QA' ? 'test' : r[0].includes('보안') ? 'review' : r[0].includes('디자이너') ? 'plan' : 'code';
      const owner=team[stage];
      return `<article class="prep-role"><header><h3>${esc(r[0])}</h3>${badge(r[1])}</header><dl>${[['왜 필요한가',r[2]],['달성할 목표',r[3]],['담당 범위',r[7]],['결과물',r[4]],['완료 조건',r[5]],['참여 시점',r[6]]].map(([label,value])=>`<dt>${label}</dt><dd>${esc(value)}</dd>`).join('')}</dl>${preparationToolExample(stage)}<div class="prep-owner">${mark(owner.tool)}<span>${esc(toolNames[owner.tool])} · ${esc(owner.model)}<br>기본 ${roles.find(([key])=>key===stage)[1]} AI 배정 예시</span></div></article>`;
    }).join('')}</div><section class="panel section prep-excluded"><h3>이번에 별도로 배정하지 않는 역할</h3>${sample.excluded.map(text=>`<p>− ${esc(text)}</p>`).join('')}</section><section class="panel"><h3>설계에 전달할 순서와 조건</h3><p>${esc(sample.order)}</p><p class="muted">${esc(sample.unknown)}</p></section></div><aside class="prep-aside"><section class="panel"><span class="prep-eyebrow">AI COORDINATOR</span><h3>조율은 설계 AI가 맡아요</h3><p>PM 역할로 목표와 범위를 정리하고, 역할 사이의 누락과 중복을 확인합니다.</p><div class="prep-owner">${mark(team.plan.tool)}<span>${esc(toolNames[team.plan.tool])}<br>${esc(team.plan.model)}</span></div>${['프로젝트 규칙·관련 코드 파악','목표와 완료 조건 정리','최소 역할 구성·담당 범위 분리','의존성·실행 한도 확인'].map((text,i)=>`<div class="prep-step"><b>0${i+1}</b><span>${text}</span></div>`).join('')}<p class="muted">위 순서는 예정 동작입니다.</p></section><section class="panel"><h3>역할 수 ≠ 동시 실행 수</h3><p>${esc(sample.decision)}</p><p>같은 AI가 여러 역할을 순서대로 맡을 수 있습니다. 구현은 담당 파일과 API 계약이 분리된 범위에서만 병렬 진행합니다.</p><p>테스트·검수의 여러 AI는 같은 결과물을 독립적으로 확인한 뒤 의견을 통합합니다.</p></section></aside></div>`}
    <div class="prep-actions"><button data-prep-replay ${preparationBusy?'disabled':''}>준비 과정 다시 보기</button>${t?.preparation ? link('stage/'+t.id,'설계 화면으로 돌아가기 →','button primary') : `<button class="primary" data-prep-continue ${preparationBusy?'disabled':''}>역할별 설계로 이어지는 예시 →</button>`}</div><p class="muted">실제 기능에서는 준비 후 설계까지 자동으로 진행하고, 기존 계획 확인 단계에서 승인을 받습니다.</p>`;
}
document.addEventListener('click', event => {
  const button=event.target.closest('[data-prep-scenario],[data-prep-replay],[data-prep-continue]');
  if(!button || button.disabled || route().page!=='preparation') return;
  if(button.hasAttribute('data-prep-scenario')){preparationScenario=button.dataset.prepScenario;render();return;}
  if(button.hasAttribute('data-prep-replay')){
    preparationBusy=true;render();clearTimeout(preparationTimer);
    preparationTimer=setTimeout(()=>{preparationBusy=false;if(route().page==='preparation')render();},1800);return;
  }
  let t=state.tasks.find(item=>item.id===route().id);
  const sample=preparationExamples[preparationScenario];
  if(!t){
    t={id:'prep-'+Date.now().toString(36),title:sample.goal,goal:sample.goal,project:state.projects[0].id,device:'Main',roles:structuredClone(state.team),step:0,tool:state.team.plan.tool,model:state.team.plan.model,ago:'방금',files:0,mode:'auto'};
    state.tasks.unshift(t);
  }
  t.preparation={version:1,scenario:preparationScenario,roles:structuredClone(sample.roles),example:true};
  t.plantext=sample.roles.map(r=>`${r[0]}: ${r[3]} / 완료 조건: ${r[5]}`).join('\n');
  t.status='plan';t.summary='역할과 완료 조건을 정리한 예시 계획입니다.';save();navigate('stage/'+t.id);
});

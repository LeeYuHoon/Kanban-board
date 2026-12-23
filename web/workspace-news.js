'use strict';
/* 데일리뉴스: 예약 작업이 날짜별로 남긴 직군별 뉴스 정리를 보여준다. 쓰기는 하지 않는다. */
const WorkspaceNews=(()=>{
 const ROLES=[['dev','개발/PO·PM'],['design','디자인'],['marketing','마케터']];
 const DAYS='일월화수목금토';
 const MODES=[['collect','매일 수집'],['receive','받아보기만'],['off','사용 안 함']];
 function label(value){const [y,m,d]=value.split('-').map(Number);return value.replaceAll('-','.')+' ('+DAYS[new Date(y,m-1,d).getDay()]+')';}
 function title(esc,item){return (item.emoji?esc(item.emoji)+' ':'')+esc(item.title);}
 function items(esc,day,role){
  const list=day.sections[role];
  if(!list)return '<p class="hint">이 날은 이 직군을 받아보지 않았습니다.</p>';
  if(!list.length)return '<p class="hint">오늘은 새로 확인된 주요 소식이 없습니다.</p>';
  return '<ol class="news-items">'+list.map((item,i)=>'<li><h3>'+(i+1)+'. '+title(esc,item)+'</h3>'+(item.summary?'<p>'+esc(item.summary)+'</p>':'')+(item.source?'<a class="text-link" href="'+esc(item.source)+'" target="_blank" rel="noopener noreferrer">출처 · '+esc(item.source.replace(/^https?:\/\//,'').split('/')[0])+' ↗</a>':'<span class="hint">출처 없음</span>')+'</li>').join('')+'</ol>';
 }
 async function mount({api,esc,tab,date,host}){
  const index=await api('daily-news');if(!host.isConnected)return;
  const days=index.days,selected=days.find(d=>d.date===date)||days[0];
  const invalid=index.invalid.length?'<div class="notice" role="status"><b>읽지 못한 파일 '+index.invalid.length+'개</b> · '+index.invalid.map(x=>esc(x.file)+' ('+esc(x.reason)+')').join(', ')+'</div>':'';
  const st=index.status,tone={succeeded:'done',received:'done',skipped:'',running:'running',failed:'attention'}[st?.result]??'',word={succeeded:'수집 완료',received:'받아옴',skipped:'최신 상태',running:'수집 중',failed:'실패'}[st?.result]||'';
  const current=st?.mode||'off',time=st?.time||'08:30';
  const result=st?.result?'<span class="tag '+tone+'" title="'+esc(st.message)+'">'+esc(word)+' · '+esc((st.at||'').slice(5,16).replace('T',' '))+'</span>':'';
  const form='<form class="news-schedule" aria-label="이 컴퓨터의 데일리뉴스 수집 설정"><label>이 컴퓨터<select name="mode">'+MODES.map(([id,name])=>'<option value="'+id+'"'+(id===current?' selected':'')+'>'+name+'</option>').join('')+'</select></label><label'+(current==='collect'?'':' hidden')+'>평일 수집 시각<input type="time" name="at" value="'+esc(time)+'" required></label><button type="submit" class="small">저장</button>'+result+'<p class="hint" role="status"></p></form>';
  const head='<div class="heading"><div><h1>데일리뉴스</h1><p>예약 작업이 남긴 직군별 실무 뉴스를 날짜별로 보관합니다.</p></div><div class="heading-actions">'+form+'</div></div>'+(st?.result==='failed'?'<div class="notice" role="alert"><b>마지막 수집이 실패했습니다.</b> '+esc(st.message)+'</div>':'');
  const bind=()=>{
   const f=host.querySelector('.news-schedule');if(!f)return;const note=f.querySelector('[role="status"]'),at=f.at.closest('label');
   const hint=()=>{at.hidden=f.mode.value!=='collect';note.textContent=f.mode.value==='receive'?'30분마다 받아오기만 합니다. Claude는 쓰지 않습니다.':f.mode.value==='collect'?'두 번째 컴퓨터는 30분 늦게 두면 겹치지 않습니다.':'자동 실행을 끕니다. 보관된 뉴스는 그대로입니다.';};
   f.mode.addEventListener('change',hint);
   f.addEventListener('submit',async e=>{e.preventDefault();if(!f.reportValidity())return;const button=f.querySelector('button');button.disabled=true;note.textContent='저장하고 있습니다…';
    try{await api('daily-news/schedule','POST',{mode:f.mode.value,at:f.at.value});if(host.isConnected)await mount({api,esc,tab,date,host});const saved=host.querySelector('.news-schedule [role="status"]');if(saved)saved.textContent='저장했습니다.';}
    catch(error){if(f.isConnected){note.textContent=error.message;button.disabled=false;}}});
  };
  if(!selected){host.innerHTML=head+invalid+'<div class="empty"><h3>아직 보관된 뉴스가 없습니다</h3><p>예약 작업이 아래 폴더에 <code>YYYY-MM-DD.json</code> 파일을 남기면 여기에 표시됩니다.</p><p class="path">'+esc(index.folder)+'</p></div>';bind();return;}
  const day=await api('daily-news?date='+selected.date);if(!host.isConnected)return;
  const tabs='<nav class="tabs" aria-label="직군">'+ROLES.map(([id,name])=>'<a href="/#news/'+id+'/'+selected.date+'"'+(id===tab?' class="active" aria-current="page"':'')+'>'+name+' <span class="count">'+(selected.counts[id]??'–')+'</span></a>').join('')+'</nav>';
  const summary=day.summary.length?'<section class="callout done news-summary"><div><div class="row between"><h3>오늘의 요약 · '+label(day.date)+' '+day.summary.length+'건</h3>'+(day.date===days[0].date?'<span class="tag done">최신</span>':'')+'</div><ul>'+day.summary.map(s=>'<li>'+title(esc,s)+(s.keywords?' - '+esc(s.keywords):'')+'</li>').join('')+'</ul></div></section>':'';
  const archive='<section class="card news-archive" aria-label="날짜별 보관"><h2>날짜별 보관</h2><p class="hint">최신 날짜가 맨 위 · 지난 기록은 그대로</p><nav>'+days.map(d=>'<a href="/#news/'+tab+'/'+d.date+'"'+(d.date===selected.date?' class="active" aria-current="date"':'')+'><span>'+label(d.date)+'</span><span>'+(d.counts[tab]===undefined?'–':d.counts[tab]+'건')+'</span></a>').join('')+'</nav></section>';
  host.innerHTML=head+invalid+tabs+'<div class="two-col"><div class="news-main">'+summary+'<section class="card"><h2>'+label(day.date)+' · '+ROLES.find(r=>r[0]===tab)[1]+'</h2>'+items(esc,day,tab)+'</section></div>'+archive+'</div>';
  bind();
 }
 return {mount,ROLES};
})();

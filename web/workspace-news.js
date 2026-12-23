'use strict';
/* 데일리뉴스: 예약 작업이 날짜별로 남긴 직군별 뉴스 정리를 보여준다. 쓰기는 하지 않는다. */
const WorkspaceNews=(()=>{
 const ROLES=[['dev','개발/PO·PM'],['design','디자인'],['marketing','마케터']];
 const DAYS='일월화수목금토';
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
  const mode=st?.mode==='collect'?'매일 수집'+(st.time?' · 평일 '+esc(st.time):''):st?.mode==='receive'?'받아보기만 · 30분마다':'사용 안 함';
  const status='<span class="tag" title="이 컴퓨터의 데일리뉴스 모드 · 바꾸기: bin/daily-news install --mode collect|receive|off">'+mode+'</span>'+(st?.result?'<span class="tag '+tone+'" title="'+esc(st.message)+'">'+esc(word)+' · '+esc((st.at||'').slice(5,16).replace('T',' '))+'</span>':'');
  const head='<div class="heading"><div><h1>데일리뉴스</h1><p>예약 작업이 남긴 직군별 실무 뉴스를 날짜별로 보관합니다.</p></div><div class="heading-actions">'+status+'</div></div>'+(st?.result==='failed'?'<div class="notice" role="alert"><b>마지막 수집이 실패했습니다.</b> '+esc(st.message)+'</div>':'');
  if(!selected){host.innerHTML=head+invalid+'<div class="empty"><h3>아직 보관된 뉴스가 없습니다</h3><p>예약 작업이 아래 폴더에 <code>YYYY-MM-DD.json</code> 파일을 남기면 여기에 표시됩니다.</p><p class="path">'+esc(index.folder)+'</p></div>';return;}
  const day=await api('daily-news?date='+selected.date);if(!host.isConnected)return;
  const tabs='<nav class="tabs" aria-label="직군">'+ROLES.map(([id,name])=>'<a href="/#news/'+id+'/'+selected.date+'"'+(id===tab?' class="active" aria-current="page"':'')+'>'+name+' <span class="count">'+(selected.counts[id]??'–')+'</span></a>').join('')+'</nav>';
  const summary=day.summary.length?'<section class="callout done news-summary"><div><div class="row between"><h3>오늘의 요약 · '+label(day.date)+' '+day.summary.length+'건</h3>'+(day.date===days[0].date?'<span class="tag done">최신</span>':'')+'</div><ul>'+day.summary.map(s=>'<li>'+title(esc,s)+(s.keywords?' - '+esc(s.keywords):'')+'</li>').join('')+'</ul></div></section>':'';
  const archive='<section class="card news-archive" aria-label="날짜별 보관"><h2>날짜별 보관</h2><p class="hint">최신 날짜가 맨 위 · 지난 기록은 그대로</p><nav>'+days.map(d=>'<a href="/#news/'+tab+'/'+d.date+'"'+(d.date===selected.date?' class="active" aria-current="date"':'')+'><span>'+label(d.date)+'</span><span>'+(d.counts[tab]===undefined?'–':d.counts[tab]+'건')+'</span></a>').join('')+'</nav></section>';
  host.innerHTML=head+invalid+tabs+'<div class="two-col"><div class="news-main">'+summary+'<section class="card"><h2>'+label(day.date)+' · '+ROLES.find(r=>r[0]===tab)[1]+'</h2>'+items(esc,day,tab)+'</section></div>'+archive+'</div>';
 }
 return {mount,ROLES};
})();

/* Real execution state only. Animation never advances a workflow. */
'use strict';
const WorkspaceStage=(()=>{
 const roles={plan:'설계',code:'구현',test:'테스트',review:'검수'}, order=Object.keys(roles);
 const statusNames={running:'실행 중',preparing:'준비 중',stopping:'중단 중',succeeded:'AI 응답 완료',failed:'실패',stopped:'중단됨',interrupted:'서버 종료',dispatching:'원격 연결 확인',waiting_capacity:'실행 자리 대기',paused:'일시정지',needs_model:'담당 선택 필요',awaiting_plan:'계획 확인 필요',awaiting_approval:'변경 확인 필요',applying:'원본 반영 중',applied:'반영 완료',cancelled:'종료됨',needs_review:'반영 상태 확인 필요'};
 let instance;
 function reset(){instance?.destroy();instance=null;}
 function mount({task,esc,mark,toolName,modelName,effortName,locationLabel}){
  reset();const host=document.querySelector('#workspace-stage');if(!host)return;
  let flow=null,runs=[],errors=new Set(),active=-1,disposed=false;
  host.innerHTML='<div class="pipeline-toolbar"><span>'+esc(locationLabel)+' · 별도 작업본에서 진행</span><button type="button" class="quiet small pipeline-motion" aria-pressed="false">움직임 끄기</button></div><div class="pipeline-layout"><div class="pipeline-visual"><canvas aria-hidden="true"></canvas><div class="pipeline-title"><small>현재 단계</small><h2 class="pipeline-stage-name">시작 전</h2><span class="pipeline-subtitle">담당과 실행 방법을 확인하세요.</span></div><div class="pipeline-nodes">'+order.map((r,i)=>'<button type="button" class="pipeline-node" data-pipeline-role="'+r+'"><span class="pipeline-symbol"></span><span class="pipeline-label"><b></b><span>'+roles[r]+'</span><small></small></span></button>').join('')+'</div><span class="pipeline-note">단계를 누르면 해당 실행 기록을 확인합니다.</span></div><div class="pipeline-inspector"><small>지금 할 일</small><h3 class="pipeline-action">시작할 준비가 됐어요</h3><dl><dt>담당</dt><dd class="pipeline-owner">—</dd><dt>모델</dt><dd class="pipeline-model">—</dd><dt>추론 노력</dt><dd class="pipeline-effort">—</dd></dl><p class="pipeline-next">자동 협업 또는 직접 실행을 선택하세요.</p><button class="pipeline-go">실행 설정 보기 →</button></div></div><div class="pipeline-steps">'+order.map((r,i)=>'<span data-pipeline-step="'+r+'">'+(i+1)+'. '+roles[r]+'</span>').join('')+'<span data-pipeline-step="approval">5. 내 확인</span></div>';
  const q=s=>host.querySelector(s),renderer=graphics(q('canvas'),q('.pipeline-visual'),()=>active);
  function syncMotion(){renderer.motion(active>=0&&motion&&!reduced.matches);}
  function go(role){document.dispatchEvent(new CustomEvent('workspace-tab',{detail:'chat'}));document.querySelector('#execution-panel')?.dispatchEvent(new CustomEvent('select-role',{detail:role}));}
  host.querySelectorAll('[data-pipeline-role]').forEach(b=>b.onclick=()=>go(b.dataset.pipelineRole));
  q('.pipeline-go').onclick=()=>{const state=flow?.status;if(['awaiting_approval','applied','needs_review'].includes(state))document.dispatchEvent(new CustomEvent('workspace-tab',{detail:'review'}));else if(flow)document.querySelector('#automation-panel')?.scrollIntoView({behavior:'smooth',block:'start'});else document.dispatchEvent(new CustomEvent('workspace-tab',{detail:'chat'}));};
  let motion=true;try{motion=localStorage.getItem('workspace-motion')!=='off';}catch{}
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  function motionLabel(){const b=q('.pipeline-motion');b.textContent=motion?'움직임 끄기':'움직임 켜기';b.setAttribute('aria-pressed',String(!motion));host.classList.toggle('motion-off',!motion);}
  q('.pipeline-motion').onclick=()=>{motion=!motion;try{localStorage.setItem('workspace-motion',motion?'on':'off');}catch{}motionLabel();syncMotion();};
  function render(){
   if(disposed)return;
   const latest=runs.find(r=>['preparing','running','stopping'].includes(r.status))||runs[0];
   const flowRelevant=flow&&(!['applied','cancelled','failed'].includes(flow.status)||!latest||latest.flow_id===flow.id);
   const group=flowRelevant?flow.parallel_group:null;
   const current=flowRelevant?(runs.find(r=>r.id===flow.current_run)||runs.find(r=>group?.members.some(m=>m.run_id===r.id)&&['preparing','running','stopping'].includes(r.status))):latest;
   const state=flowRelevant?flow.status:latest?.status;
   const role=flowRelevant?(flow.stage==='preparation'?'plan':['validate','browser'].includes(flow.stage)?'test':flow.stage):latest?.role;
   const connected=!errors.size&&!flow?.sync_error&&!current?.error?.startsWith('연결 복구 대기:');
   active=connected&&current?.status==='running'&&(!flowRelevant||['running','waiting_capacity'].includes(state))?order.indexOf(role):-1;
   const assigned=flowRelevant?flow.roles:task.roles;
   order.forEach((r,i)=>{
    const b=q('[data-pipeline-role="'+r+'"]'),a=current?.role===r&&current.tool!=='validator'?current:assigned[r];
    const validation=current?.role===r&&current.tool==='validator';
    b.querySelector('.pipeline-symbol').innerHTML=validation?'<svg class="sym" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 4 4 10-10" fill="none" stroke="currentColor" stroke-width="2"/></svg>':mark(a.tool);b.querySelector('b').textContent=validation?(flowRelevant&&flow.stage==='browser'?'브라우저 확인':'검증 명령'):(assigned[r].additional?.length?[assigned[r],...assigned[r].additional].map(m=>toolName[m.tool]||m.tool).join(' + '):toolName[a.tool]||a.tool);
    b.querySelector('.pipeline-label small').textContent=validation?(flowRelevant&&flow.stage==='browser'?'Chrome · 화면 캡처':(flow?.validation||[]).join(' ')):(assigned[r].additional?.length?(1+assigned[r].additional.length)+'명 · 개별 결과 통합':modelName(a));
    b.querySelector('.pipeline-label small').title=b.querySelector('.pipeline-label small').textContent;
    b.classList.toggle('active',i===active);
    const done=flowRelevant?['awaiting_approval','applied'].includes(state)||(order.indexOf(role)>i&&flow.attempts?.some(a=>a.stage===r)):runs.find(run=>run.role===r)?.status==='succeeded';
    b.classList.toggle('done',!!done);b.setAttribute('aria-label',roles[r]+' · '+(i===active?'지금 실행 중':done?'응답 완료':'실행 기록 보기'));
    q('[data-pipeline-step="'+r+'"]').classList.toggle('current',r===role&&!['awaiting_approval','applied'].includes(state));q('[data-pipeline-step="'+r+'"]').classList.toggle('done',!!done);
   });
   const a=current||(assigned[role]||{});
   
   q('.pipeline-subtitle').textContent=flowRelevant&&flow.stage==='preparation'?'AI 작업 준비 · 역할과 완료 조건을 정리합니다.':flowRelevant&&flow.stage==='validate'?'테스트 명령으로 실제 결과를 검증합니다.':flowRelevant&&flow.stage==='browser'?'실제 Chrome에서 화면을 열어 확인합니다.':role?(statusNames[state]||''):'자동 진행을 시작하거나 대화에서 직접 지시하세요.';
   q('.pipeline-stage-name').textContent=state==='applied'&&flowRelevant?'완료':['awaiting_approval','applying','applied','needs_review'].includes(state)&&flowRelevant?'내 확인':flowRelevant&&flow.stage==='preparation'?'AI 작업 준비':flowRelevant&&flow.stage==='validate'?'검증 명령':flowRelevant&&flow.stage==='browser'?'브라우저 확인':role?roles[role]:'시작 전';
   q('.pipeline-action').textContent=!connected?'마지막 수신 상태를 표시합니다':state==='awaiting_plan'?'계획을 확인해 주세요':state==='awaiting_approval'?'변경을 확인해 주세요':state==='needs_model'?'이어받을 AI를 선택하세요':state==='applied'?'원본 반영을 마쳤어요':active>=0?roles[role]+' 작업을 수행하고 있어요':statusNames[state]||'시작할 준비가 됐어요';
   q('.pipeline-owner').textContent=a.tool==='validator'?(flowRelevant&&flow.stage==='browser'?'브라우저 확인':'검증 명령'):toolName[a.tool]||'—';q('.pipeline-model').textContent=a.tool&&a.tool!=='validator'?modelName(a):'—';q('.pipeline-effort').textContent=a.tool&&a.tool!=='validator'?effortName(a):'—';
   if(group&&group.stage===role){q('.pipeline-owner').textContent=group.members.map(m=>toolName[m.assignment.tool]||m.assignment.tool).join(' + ');q('.pipeline-model').textContent=group.members.map(m=>modelName(m.assignment)).join(' / ');q('.pipeline-effort').textContent=group.members.map(m=>effortName(m.assignment)).join(' / ');}
   q('.pipeline-next').textContent=!connected?'연결이 복구되면 상태를 다시 확인합니다. 작업을 자동으로 재전송하지 않습니다.':flow?.error||current?.error||(state==='awaiting_plan'?'범위·완료 조건을 수정하고 계획을 승인하세요.':state==='awaiting_approval'?'검증 결과와 변경 코드를 확인한 뒤 반영하세요.':'출력과 작업 파일은 실행별로 보관합니다.');
   q('[data-pipeline-step="approval"]').classList.toggle('current',state==='awaiting_approval');q('[data-pipeline-step="approval"]').classList.toggle('done',state==='applied');
   q('.pipeline-go').textContent=['awaiting_approval','applied','needs_review'].includes(flow?.status)?'변경·검증 열기 →':flow?'계획·진행 상태 보기 ↓':'대화에서 직접 지시 →';
   renderer.geometry();syncMotion();
  }
  instance={update(kind,value){if(kind==='flow')flow=value;if(kind==='runs')runs=value;errors.delete(kind);render();},error(kind){errors.add(kind);render();},destroy(){disposed=true;renderer.destroy();}};
  motionLabel();render();
 }
 function graphics(canvas,visual,getActive){
  let gl,program,buffer,vs,fs,uniforms={},raf=0,time=0,last=0,on=false,visible=true,lost=false,disposed=false;
  let coords=new Float32Array(8),radius=.045;
  const vertex='attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}';
  const fragment=`precision highp float;uniform vec2 res;uniform float tm;uniform float active;uniform float radius;uniform vec2 nodes[4];
  float glow(float d,float w){return exp(-abs(d)/w);}float segment(vec2 p,vec2 a,vec2 b){vec2 v=b-a;float u=clamp(dot(p-a,v)/max(dot(v,v),.00001),0.,1.);return length(p-a-v*u);}
  void main(){vec2 uv=gl_FragCoord.xy/res;uv.y=1.-uv.y;float asp=res.x/res.y;vec2 p=(uv-.5)*vec2(asp,1.);vec3 c=vec3(.57,.84,.96),col=vec3(.033,.055,.043);float y=.08;
   vec2 grid=fract(gl_FragCoord.xy/30.)-.5;col+=c*exp(-dot(grid,grid)*230.)*.025;
   col+=c*glow(p.y-y,.0015)*.12*step(.10,uv.x)*step(uv.x,.90);
   for(int i=0;i<4;i++){vec2 a=(nodes[i]-.5)*vec2(asp,1.);float box=max(abs(p.x-a.x)-asp*.095,abs(p.y-y)-.17);col+=c*glow(box,.001)*.045;
    if(abs(float(i)-active)>.5)continue;vec2 delta=p-a;float r=radius+.012,angle=atan(delta.y,delta.x),trail=pow(fract((angle-tm*.9)/6.2831853),9.);col+=c*glow(length(delta)-r,.0015)*(.12+trail*.95);col+=c*glow(length(delta)-r,.006)*trail*.13;
    vec2 head=a+r*vec2(cos(tm*.9),sin(tm*.9));col+=vec3(.8,.94,1.)*exp(-length(p-head)*650.)*.7;
    vec2 from=vec2(a.x,y),to=vec2(min(a.x+asp*.245,asp*.40),y);col+=c*glow(segment(p,from,to),.0015)*.27;
    for(int j=0;j<2;j++){float f=fract(tm*.19+float(j)*.5);vec2 point=mix(from,to,f);col+=c*exp(-length(p-point)*320.)*.85*smoothstep(0.,.1,f)*(1.-smoothstep(.85,1.,f));}
   }gl_FragColor=vec4(col,1.);}`;
  function shader(type,source){const s=gl.createShader(type);gl.shaderSource(s,source);gl.compileShader(s);if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw Error('shader');return s;}
  function init(){try{gl=canvas.getContext('webgl',{alpha:false,antialias:false,powerPreference:'low-power'});if(!gl)throw Error('webgl');vs=shader(gl.VERTEX_SHADER,vertex);fs=shader(gl.FRAGMENT_SHADER,fragment);program=gl.createProgram();gl.attachShader(program,vs);gl.attachShader(program,fs);gl.linkProgram(program);if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error('link');gl.useProgram(program);buffer=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,buffer);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,1,-1,-1,1,-1,1,1,-1,1,1]),gl.STATIC_DRAW);const a=gl.getAttribLocation(program,'p');gl.enableVertexAttribArray(a);gl.vertexAttribPointer(a,2,gl.FLOAT,false,0,0);['res','tm','active','radius','nodes[0]'].forEach(k=>uniforms[k]=gl.getUniformLocation(program,k));lost=false;visual.classList.remove('graphics-unavailable');geometry();schedule();}catch{lost=true;visual.classList.add('graphics-unavailable');}}
  function draw(){if(!gl||lost||disposed)return;gl.useProgram(program);gl.uniform2f(uniforms.res,canvas.width,canvas.height);gl.uniform1f(uniforms.tm,time);gl.uniform1f(uniforms.active,getActive());gl.uniform1f(uniforms.radius,radius);gl.uniform2fv(uniforms['nodes[0]'],coords);gl.drawArrays(gl.TRIANGLES,0,6);}
  function geometry(){if(disposed)return;const r=visual.getBoundingClientRect();if(!r.width||!r.height)return;const scale=Math.min(devicePixelRatio||1,1.25,1400/r.width,800/r.height);canvas.width=Math.round(r.width*scale);canvas.height=Math.round(r.height*scale);visual.querySelectorAll('.pipeline-symbol').forEach((el,i)=>{const b=el.getBoundingClientRect();coords[i*2]=(b.x+b.width/2-r.x)/r.width;coords[i*2+1]=(b.y+b.height/2-r.y)/r.height;radius=b.width/2/r.height;});if(gl&&!lost)gl.viewport(0,0,canvas.width,canvas.height);draw();}
  function frame(ts){raf=0;if(!on||!visible||document.hidden||lost||disposed)return;if(!last)last=ts;if(ts-last>=1000/30){time+=Math.min((ts-last)/1000,.1);last=ts;draw();}raf=requestAnimationFrame(frame);}
  function schedule(){cancelAnimationFrame(raf);raf=0;last=0;if(on&&visible&&!document.hidden&&!lost&&!disposed)raf=requestAnimationFrame(frame);draw();}
  const resize=new ResizeObserver(geometry),intersection=new IntersectionObserver(([e])=>{visible=e.isIntersecting;schedule();});resize.observe(visual);intersection.observe(visual);document.addEventListener('visibilitychange',schedule);
  const contextLost=e=>{e.preventDefault();lost=true;visual.classList.add('graphics-unavailable');schedule();},restore=()=>init();canvas.addEventListener('webglcontextlost',contextLost);canvas.addEventListener('webglcontextrestored',restore);init();
  return {geometry,motion(value){if(on!==value){on=value;schedule();}else draw();},destroy(){disposed=true;cancelAnimationFrame(raf);resize.disconnect();intersection.disconnect();document.removeEventListener('visibilitychange',schedule);canvas.removeEventListener('webglcontextlost',contextLost);canvas.removeEventListener('webglcontextrestored',restore);if(gl&&!lost){gl.deleteBuffer(buffer);gl.deleteProgram(program);gl.deleteShader(vs);gl.deleteShader(fs);gl.getExtension('WEBGL_lose_context')?.loseContext();}}};
 }
 return {mount,reset,update:(kind,value)=>instance?.update(kind,value),error:kind=>instance?.error(kind)};
})();

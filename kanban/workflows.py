"""Persistent plan/code/validate/test/review state machine; final apply is explicit."""
import fcntl
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import uuid

from . import automation, browser_check, browser_followup, collaboration as c, executions as runs
from .git_setup import UNTOUCHED
from .store import now
from .workspace_artifacts import TEST_SETTINGS, capture, protected_tests, protected_rules, answers, patch_bytes, settled
from .validation_worker import arguments

STAGES=('preparation','plan','code','validate','browser','test','review')
ACTIVE=('running','waiting_capacity')
LOCKED=(*ACTIVE,'paused','needs_model','awaiting_plan','awaiting_approval','applying','needs_review')


DEFERRED='보류'


def answers_text(answers):
    """The user's decisions as the prompt text every stage after preparation receives."""
    lines=['사용자 결정 답변 (설계 전에 물은 질문에 대한 사용자의 답. 미응답·보류는 승인이 아니므로 임의로 가정하지 말고 미확정으로 남기세요):']
    for index,item in enumerate(answers['items']):
        given=' / '.join(filter(None,[item['choice'],item['detail']])) or '미응답'
        lines.append('%d. %s\n   답: %s'%(index+1,item['question'],given))
    if answers.get('extra'):lines.append('추가 지시: '+answers['extra'])
    return '\n'.join(lines)+'\n'


def confirmed(state):
    """Items the user checked by hand on exactly the code that is verified now; any code change drops them."""
    return [item for entry in state.get('confirmations',[]) if entry['digest']==state.get('verified_digest') for item in entry['items'] if item['result']=='ok']


def accepted(state):
    """Rejections the user decided to leave as they are, for exactly the code that is verified now."""
    return [entry for entry in state.get('acceptances',[]) if entry['digest']==state.get('verified_digest')]


def confirmed_text(state):
    items=confirmed(state)
    if not items:return ''
    return '사용자가 지금과 같은 코드에서 직접 확인한 항목 (확인하지 못한 항목으로 다시 보고하지 마세요):\n'+''.join('- '+i['item']+(' / 메모: '+i['note'] if i['note'] else '')+'\n' for i in items)


def no_tests(store,run_id):
    """Whether a finished validation command reported that it ran no test at all."""
    with store.connect() as db:rows=db.execute("SELECT text FROM workspace_run_output WHERE run_id=? AND channel='stdout' ORDER BY seq DESC LIMIT 5",(run_id,)).fetchall()
    for row in rows:
        try:value=json.loads(row['text'])
        except ValueError:continue
        if isinstance(value,dict) and value.get('type')=='turn.completed':return value.get('tests')==0
    return False


def command_output(store,run_id):
    """What the user's command printed last, as text for the AI that has to fix it."""
    printed=[]
    for line in runs.tail(store,run_id).splitlines():
        try:item=json.loads(line).get('item',{})
        except (ValueError,AttributeError):continue
        if item.get('type')=='command_execution':printed=['종료 코드 '+str(item.get('exit_code'))+'\n'+str(item.get('aggregated_output',''))]
        elif item.get('type')=='command_output':printed.append(str(item.get('text','')))
    return re.sub(r'\x1b\[[0-9;]*m','',''.join(printed))[-12000:]


def workspace_ready(run):
    """Whether a run left a complete work copy that the next run can continue in."""
    return bool(run.get('workspace')) and (run['status']=='succeeded' or run.get('delivery') not in (None,'','{}')) and Path(run['workspace']).is_dir()


def validation_result(state):
    """pass, empty (the command ran no test) or fail for exactly the code that is verified now; None when not checked."""
    result=state.get('validation_result')
    return result['result'] if result and result['digest']==state.get('verified_digest') else None


NO_TESTS_TEXT='검증 명령은 오류 없이 끝났지만 실행된 테스트가 0건입니다. 프로그램 검증을 통과한 근거로 쓰지 마세요. 테스트가 없다는 사실만으로 실패 판정하지 말고(목표나 계획이 테스트 작성을 요구한 경우는 제외), 목표 충족 여부를 직접 확인하세요.\n'


def changed_files(run):
    """Every file that differs from the start of the work, as git sees it: [(status, name)]."""
    def names(*args):
        raw=subprocess.run(['git','-C',run['workspace'],*args],capture_output=True,timeout=20,check=True).stdout
        return [os.fsdecode(part) for part in raw.split(b'\0') if part]
    tracked=names('diff','--no-ext-diff','--no-renames','--name-status','-z',run['base_commit'])
    return list(zip(tracked[::2],tracked[1::2]))+[('A',name) for name in names('ls-files','-z','--others','--exclude-standard')]


# The guard below stops the flow on any of these, so the stages that choose or change files must hear about it first.
TEST_FILES_TEXT=('기존 테스트 보호: 이 작업을 시작할 때 이미 있던 테스트 파일(tests·test·__tests__ 폴더 안의 모든 파일, test_*, *.test.*, *.spec.*)과 검증 설정('+', '.join(TEST_SETTINGS)+')은 '
                 '수정하거나 지우지 마세요. 테스트를 덧붙이는 것도 수정이며, 한 글자라도 바뀌면 프로그램이 작업을 멈춥니다. 새 테스트는 새 파일에 작성하세요. '
                 '작업 준비 기록이나 설계 기록에 기존 테스트 파일을 고친다고 적혀 있어도 이 규칙이 우선합니다. '
                 '목표를 이루려면 기존 파일을 꼭 바꿔야 할 때는 바꾸지 말고, 어떤 파일을 왜 바꿔야 하는지 답에 적으세요.\n')


def facts_text(store,state):
    """What the program itself established about exactly this code. Reviewers may be unable to run commands, and without
    this they ask the user to confirm what was already checked."""
    lines=[]
    if validation_result(state)=='pass':
        printed=command_output(store,state['validation_result']['run_id']).strip()[-1500:]
        lines.append('- 검증 명령 `'+' '.join(state['validation'])+'` 을 지금과 같은 코드에서 실행했고 종료 코드 0으로 끝났습니다.'+(' 출력 끝부분:\n'+printed if printed else ''))
    if state.get('parent') and state.get('verified_digest'):
        try:files=changed_files(runs.detail(store,state['parent']))
        except (ValueError,OSError,TypeError,subprocess.SubprocessError):files=None
        if files is not None:
            names={'A':'추가','M':'수정','D':'삭제'}
            lines.append('- 작업 시작 시점과 비교해 바뀐 파일은 아래가 전부입니다 (git 기준, .gitignore 대상 제외):\n'+('\n'.join('  '+names.get(kind[:1],kind)+' '+name for kind,name in files[:200]) or '  없음')+('\n  외 %d개'%(len(files)-200) if len(files)>200 else ''))
    if not lines:return ''
    return '프로그램이 직접 확인한 사실 (확인된 근거로 쓰고, 이 항목을 unverified로 다시 보고하지 마세요. 테스트 통과가 목표 충족을 뜻하지는 않으니 테스트가 다루지 않는 조건은 코드에서 확인하세요):\n'+'\n'.join(lines)+'\n'


def remember(state,who,text):
    """Keep what sent the change back, so that later stages do not undo each other's corrections."""
    state['decisions']=(state.get('decisions',[])+[dict(who=who,text=text)])[-6:]


def rejection_text(feedback):
    try:value=json.loads(feedback)
    except ValueError:return feedback[:1200]
    if not isinstance(value,dict):return feedback[:1200]
    found=['('+str(f.get('severity') or '심각도 없음')+') '+str(f.get('title',''))+' — '+str(f.get('evidence',''))[:400] for f in value.get('findings') or [] if isinstance(f,dict)]
    return '\n  '.join([str(value.get('summary',''))[:500]]+found[:6])


LOW_TEXT='severity가 low인 지적은 고치지 말고 그대로 두세요. 남아 있으면 반영 전에 사용자가 보고 정합니다. medium 이상만 고치세요.'


def has_low(feedback):
    try:value=json.loads(feedback)
    except ValueError:return False
    return isinstance(value,dict) and any(isinstance(f,dict) and f.get('severity')=='low' for f in value.get('findings') or [])


def decisions_text(state):
    decisions=state.get('decisions',[])
    if state['stage']=='code':decisions=decisions[:-1]  # the last one is the feedback to work on
    if not decisions:return ''
    return ('이 변경을 되돌려 보낸 이전 판정과 사용자 결정 (오래된 순, 이미 반영을 시도한 기록입니다):\n'
            +'\n'.join('- ['+d['who']+'] '+d['text'] for d in decisions)
            +'\n사용자 결정이 AI 판정보다 우선합니다. '
            +('이전 지적을 되살리지 않게 수정하세요.\n' if state['stage']=='code' else
              '앞선 판정이 요구한 수정을 되돌리라는 지적을 fail로 답하지 마세요. 목표와 설계가 정하지 않아 판정이 서로 충돌하는 동작은 unverified에 넣고, reason에 두 해석을, how에 사용자가 정할 내용을 쓰세요.\n'))


def migrate(db):
    db.execute('''CREATE TABLE IF NOT EXISTS workspace_flows(
        id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES collaboration_tasks(id),
        status TEXT NOT NULL,document TEXT NOT NULL,request_payload TEXT NOT NULL,updated_at TEXT NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS workspace_flow_task ON workspace_flows(task_id,updated_at)')
    db.execute('CREATE INDEX IF NOT EXISTS workspace_flow_status ON workspace_flows(status)')


def busy_seconds(rows):
    """Seconds during which at least one run of the flow was active (overlaps counted once)."""
    current=datetime.now(timezone.utc)
    spans=sorted((datetime.fromisoformat(r['created_at']),datetime.fromisoformat(r['finished_at']) if r['finished_at'] else current) for r in rows)
    total=0.0;start=end=None
    for left,right in spans:
        if end is None or left>end:
            if end is not None:total+=max(0,(end-start).total_seconds())
            start,end=left,right
        elif right>end:end=right
    if end is not None:total+=max(0,(end-start).total_seconds())
    return total


def detail(store,identifier):
    c.identifier(identifier)
    with store.connect() as db:row=db.execute('SELECT document FROM workspace_flows WHERE id=?',(identifier,)).fetchone()
    if not row:raise ValueError('자동 협업을 찾을 수 없습니다.')
    return json.loads(row['document'])


def listing(store,task_id):
    c.identifier(task_id)
    with store.connect() as db:
        states=[json.loads(r['document']) for r in db.execute('SELECT document FROM workspace_flows WHERE task_id=? ORDER BY updated_at DESC LIMIT 30',(task_id,))]
    automation.usage(store,states)
    return states


class Engine:
    def __init__(self,store,runner):
        self.store,self.runner=store,runner
        self.lock=threading.RLock();self.stopping=threading.Event()
        self.thread=threading.Thread(target=self._loop,daemon=True)
        with store.connect() as db:
            rows=list(db.execute("SELECT document FROM workspace_flows WHERE status IN ('running','waiting_capacity','applying')"))
            for row in rows:
                state=json.loads(row['document'])
                if state.get('scheduled'):continue
                if state.get('pending_run') and not state.get('current_run'):
                    previous=db.execute('SELECT id FROM workspace_runs WHERE id=? AND flow_id=?',(state['pending_run'],state['id'])).fetchone()
                    if previous:
                        state['current_run']=previous['id'];state['pending_run']=None
                        if not state['root_run']:state['root_run']=previous['id']
                        state['attempts'].append({'stage':state['stage'],'run_id':previous['id']})
                # Only the runner can establish that the old worker released its slot.
                # An interrupted write, graph child or application always needs human review.
                if (automation.automatic(state) and state['status']=='running'
                        and state.get('current_run') and state['stage'] in ('plan','test','review')
                        and not state.get('parallel_group') and not state['automation'].get('recovered')):
                    interrupted=db.execute("""SELECT 1 FROM workspace_runs r
                        JOIN collaboration_tasks t ON t.id=r.task_id JOIN boards b ON t.board_id=b.id
                        WHERE r.id=? AND r.flow_id=? AND r.status='interrupted' AND r.write_allowed=0
                        AND b.origin!='internal' AND t.archived=0 AND t.revision=?""",
                        (state['current_run'],state['id'],state['revision'])).fetchone()
                    if interrupted:
                        self._save(state,db)
                        continue
                state['status']='needs_review' if state['status']=='applying' else 'paused'
                state['error']='서버가 종료되었습니다. 상태를 확인한 뒤 직접 재개하세요.';self._save(state,db)

    def start_polling(self):self.thread.start()

    def _save(self,state,db=None):
        if state.get('tool_manifest'):
            from .preparation_tools import report
            state['tool_report']=report(self.store,state)
        state['updated_at']=now()
        if db is None:
            with self.store.connect() as connection:self._save(state,connection)
        else:db.execute('UPDATE workspace_flows SET status=?,document=?,updated_at=? WHERE id=?',(state['status'],json.dumps(state,ensure_ascii=False),state['updated_at'],state['id']))
        return state

    def create(self,task_id,data):
        if not {'id','revision','validation','max_retries'}<=set(data) or set(data)-{'id','revision','validation','max_retries','plan_gate','max_seconds','max_runs','preparation','browser','automation'}:raise ValueError('자동 협업 요청을 확인하세요.')
        if data.get('plan_gate',True) is not True:raise ValueError('계획 확인은 생략할 수 없습니다.')
        if type(data.get('preparation',False)) is not bool:raise ValueError('작업 준비 설정을 확인하세요.')
        identifier=c.identifier(data['id']);arguments(data['validation'])
        browser=browser_check.config(data.get('browser'))
        max_seconds,max_runs=data.get('max_seconds',1800),data.get('max_runs',12)
        if data.get('preparation') and type(max_runs) is int and max_runs<6:raise ValueError('작업 준비를 포함한 협업은 최소 6회 실행 예산이 필요합니다.')
        if type(max_seconds) is not int or not 60<=max_seconds<=7200 or type(max_runs) is not int or not 5<=max_runs<=20:raise ValueError('실행 예산은 60~7200초, 5~20회 범위로 지정하세요.')
        if browser:
            if type(max_runs) is int and max_runs<6+bool(data.get('preparation')):raise ValueError('브라우저 확인을 포함한 협업은 실행 예산이 1회 더 필요합니다.')
            browser_check.require()
        if type(data['max_retries']) is not int or not 0<=data['max_retries']<=2:raise ValueError('자동 수정 횟수는 0~2회로 지정하세요.')
        task=c.detail(self.store,task_id)
        if task['archived'] or task['revision']!=c.revision(data['revision']):raise c.Conflict('협업이 변경되었습니다.')
        options=automation.configure(self.store,task,data['automation']) if 'automation' in data else None
        request=json.dumps(data,sort_keys=True)
        with self.lock,self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous=db.execute('SELECT request_payload FROM workspace_flows WHERE id=?',(identifier,)).fetchone()
            if previous:
                if previous['request_payload']!=request:raise c.Conflict('동일 자동 협업 ID의 내용이 다릅니다.')
                return detail(self.store,identifier)
            if db.execute("SELECT 1 FROM workspace_flows WHERE task_id=? AND status NOT IN ('cancelled','applied','failed')",(task_id,)).fetchone():raise c.Conflict('진행 중인 자동 협업을 먼저 종료하세요.')
            if db.execute("SELECT 1 FROM workspace_runs WHERE task_id=? AND status IN ('preparing','running','stopping')",(task_id,)).fetchone():raise c.Conflict('직접 실행을 먼저 종료하세요.')
            state=dict(max_seconds=max_seconds,max_runs=max_runs,failure_fingerprints=[],id=identifier,task_id=task_id,revision=task['revision'],roles=task['roles'],goal=task['goal'],stage='preparation' if data.get('preparation') else 'plan',status='running',validation=data['validation'],max_retries=data['max_retries'],retries=0,current_run=None,parent=None,root_run=None,attempts=[],error=None,feedback='',plan_gate=True,plan_revision=0,plan_versions=[],created_at=now(),updated_at=now())
            if options:
                state['automation']=options
                if options.get('start_at'):state.update(status='waiting_capacity',scheduled=True)
            if browser:state['browser_check']=browser
            db.execute('INSERT INTO workspace_flows VALUES (?,?,?,?,?,?)',(identifier,task_id,state['status'],json.dumps(state,ensure_ascii=False),request,state['updated_at']))
        return state

    def _context(self,state):
        text='자동 협업 단계: '+state['stage']+'\n'
        from .parallel_reviews import FORMAT, notes_text
        if state['stage']=='preparation':
            from .team_preparation import PROMPT
            text+=PROMPT+'\n허용된 설치·검증 완료 도구 후보 (빈 목록이면 기본 기능 우선):\n'+json.dumps(state.get('tool_candidates',[]),ensure_ascii=False)+'\n'
        if state.get('preparation'):
            text+='검증된 작업 준비 기록 (전문 역할별 목표·범위·완료 조건을 설계와 구현에 반영):\n'+json.dumps(state['preparation'],ensure_ascii=False)+'\n'
        if state['stage'] in ('preparation','plan'):
            # The planning AI doubles as PM: it sees where this task sits in the project plan.
            from .project_manager import context as pm_context
            with self.store.connect() as db:text+=pm_context(db,state['task_id'])
        if state['stage']=='plan':
            text+='구현하지 말고 작업 계획을 작성하세요. 작업 범위, 순서, 단계별 완료 조건, 검증 방법을 짧게 정리하세요. '
            text+=('이 계획은 자동 승인됩니다. 주어진 목표와 허용 범위를 지키세요.\n' if automation.automatic(state) else '사용자가 확인한 계획만 구현합니다.\n')
        if state['stage']=='review':text+='테스트 결과와 목표 충족 여부를 확인하세요. 검수 결과를 JSON 하나로 답하세요: '+FORMAT
        if state['stage']=='test' and len(c.members(state['roles']['test']))<=1:text+='검증 명령 결과와 테스트 누락·회귀를 확인하세요. 테스트·검수 결과를 JSON 하나로 답하세요: '+FORMAT
        if state['stage'] in ('test','review'):text+=(NO_TESTS_TEXT if validation_result(state)=='empty' else '')+facts_text(self.store,state)+browser_check.context(self.store,state)+confirmed_text(state)+notes_text(state)
        if state['stage'] in ('code','test','review'):text+=decisions_text(state)
        if state.get('asked_again')==state['stage']:text+='직전 답에서 판정 JSON을 읽지 못했습니다. 설명 문장 없이 위 형식의 JSON 하나만 답하세요.\n'
        if state.get('answers') and state['stage']!='preparation':text+=answers_text(state['answers'])
        if state.get('plan'):text+='설계 기록:\n'+state['plan']+'\n'
        if state.get('feedback'):text+='직전 검증·검수 결과:\n'+state['feedback'][-12000:]+'\n'
        if state['stage'] in ('preparation','plan','code'):text+=TEST_FILES_TEXT  # last, so it also corrects an approved plan
        if state['stage'] in ('test','review'):text+=browser_followup.context(state)
        return text+automation.context(state)

    def _launch(self,state):
        if state['stage']=='preparation' and 'tool_candidates' not in state:
            from .preparation_tools import inventory
            state['tool_candidates']=inventory(self.store,state['task_id'],state['roles'])
        stage=state['stage'];identifier=state.get('pending_run') or uuid.uuid4().hex
        state['pending_run']=identifier;self._save(state)
        role='plan' if stage=='preparation' else 'test' if stage in ('validate','browser') else stage
        data=dict(id=identifier,role=role,revision=state['revision'],mode='worktree',assignment=state['roles'][role])
        if state.get('parent'):data['parent']=state['parent']
        validation_args=None
        if stage=='validate':
            from . import browser_suite
            validation_args=state['validation']
            if browser_suite.module_name(validation_args) and browser_suite.selected(state,runs.detail(self.store,state['parent'])['workspace']):
                validation_args=dict(browser_suite=validation_args)
                automation.event(state,'Google Chrome 격리 시험 · '+state['validation'][-1])
        elif stage=='browser':
            validation_args=browser_followup.settings(state)
        run=self.runner.start(state['task_id'],data,flow_id=state['id'],write_allowed=stage=='code',context=self._context(state),validation_args=validation_args)
        state.update(current_run=run['id'],pending_run=None,status='running',error=None)
        if not state['root_run']:state['root_run']=run['id']
        entry={'stage':stage,'run_id':run['id']}
        if state.get('approved_plan_revision'):entry.update(plan_revision=state['approved_plan_revision'],plan_sha256=hashlib.sha256(state['plan'].encode()).hexdigest())
        state['attempts'].append(entry)
        self._save(state)

    def _retry(self,state,feedback):
        state.pop('rejected_pending',None)
        state['feedback']=feedback[-12000:]
        if state.get('stage') in ('test','review'):
            remember(state,{'test':'테스트 담당','review':'검수 담당'}[state['stage']],rejection_text(feedback))
            if has_low(feedback):state['feedback']+='\n'+LOW_TEXT
        fingerprint=hashlib.sha256(feedback.strip().encode()).hexdigest()
        history=state.setdefault('failure_fingerprints',[]);history.append(fingerprint)
        if len(history)>=2 and history[-1]==history[-2]:
            state.update(status='paused',restart_code=True,error='같은 검증 오류가 반복되어 자동 수정을 멈췄습니다. 원인과 담당을 확인하세요.')
        elif state['retries']<state['max_retries']:
            state.update(stage='code',current_run=None,retries=state['retries']+1,status='running',error='검증 실패로 한 번 더 수정합니다.')
        else:state.update(status='paused',restart_code=True,error='검증·검수를 통과하지 못했습니다. 출력과 작업본을 확인하세요.')
        if state.get('automation'):
            automation.event(state,'자동 수정 '+str(state['retries'])+'회 · '+state['error'])
            automation.manual_gate(state)
        if state['status']=='paused' and state['stage'] in ('test','review'):self.hold_rejection(state,json.loads(feedback))
        self._save(state)

    def hold_rejection(self,state,result):
        """Retries are used up on an AI's judgement, not on a failed command: the user may overrule it for this exact code."""
        state['rejected_pending']=dict(id=uuid.uuid4().hex,stage=state['stage'],digest=state['verified_digest'],result=result,created_at=now())

    def tick(self,identifier):
        with self.lock:
            state=detail(self.store,identifier)
            if state['status'] not in ACTIVE:return
            if state.get('scheduled'):
                if datetime.now(timezone.utc).timestamp()<state['automation']['start_at']:return
                task=c.detail(self.store,state['task_id'])
                state.pop('scheduled')
                if task['archived'] or task['revision']!=state['revision']:
                    state.update(status='failed',error='예약 후 작업이 변경되었습니다. 다시 예약하세요.')
                    self._save(state);return
                automation.event(state,'예약 시각 도달 · 실행 시작')
                state.update(status='running')
                self._save(state)
            with self.store.connect() as db:budget_runs=db.execute('SELECT created_at,finished_at FROM workspace_runs WHERE flow_id=?',(identifier,)).fetchall()
            elapsed=busy_seconds(budget_runs)
            if elapsed>=state.get('max_seconds',1800) or (not state['current_run'] and not state.get('parallel_group') and len(budget_runs)>=state.get('max_runs',12)):
                from .parallel_reviews import stop
                stop(self,state)
                if state['current_run']:
                    active=runs.detail(self.store,state['current_run'])
                    if active['status'] in runs.ACTIVE:self.runner.stop_run(active['id'])
                state.update(status='paused',budget_exhausted=True,error='전체 실행 시간 또는 시도 예산에 도달했습니다. 확인 후 새 협업을 준비하세요.');self._save(state);return
            if state['stage'] in ('test','review') and (state.get('parallel_group') or len(c.members(state['roles'][state['stage']]))>1):
                from .parallel_reviews import tick,stop
                try:tick(self,state)
                except (ValueError,OSError) as exc:
                    stop(self,state);state.update(status='paused',error=str(exc));self._save(state)
                return
            if not state['current_run']:
                try:self._launch(state)
                except c.Conflict as exc:
                    retryable=any(text in str(exc) for text in ('동시 실행 한도','정리 중','이미 실행 중'))
                    state.update(status='waiting_capacity' if retryable else 'paused',error=str(exc));self._save(state)
                except (ValueError,OSError) as exc:state.update(status='paused',error=str(exc));self._save(state)
                return
            run=runs.detail(self.store,state['current_run'])
            if run['status'] in runs.ACTIVE:return
            # A completed record can precede the supervisor releasing its workspace lock.
            if run['id'] in self.runner.children:return
            if run['status']=='succeeded' or workspace_ready(run):state['parent']=run['id']
            if browser_followup.pending(state):
                if run['status']=='succeeded' and capture(run['workspace'])['digest']!=state['verified_digest']:
                    state.update(status='paused',restart_code=True,error='추가 검증 중 코드가 변경되었습니다. 다시 검증하세요.')
                    state['followup']['finished_at']=now()
                    self._save(state);return
                browser_followup.finish(self,state,run,browser_check.load(self.store,run['id']))
                return
            if run['status']!='succeeded':
                if state['stage']=='browser':
                    report=browser_check.load(self.store,run['id'])
                    if run['status']=='failed' and run.get('failure_kind')!='validation_environment' and report:
                        state['browser']=dict(report,run_id=run['id'],digest=state['verified_digest'])
                        self._retry(state,browser_check.describe(report));return
                    if run['status']=='failed':
                        state.update(status='paused',error='브라우저 확인을 실행하지 못했습니다. 코드 수정은 시작하지 않았습니다. '+self._failure(run['id']));self._save(state);return
                if state['stage']=='validate':
                    if run.get('failure_kind')=='validation_environment':
                        state.update(status='paused',error=self._failure(run['id']) or '검증 실행 환경을 준비해야 합니다. Gradle 잠금 소켓·도구 설치·오프라인 의존성을 실행 로그에서 확인하세요. 자동 코드 수정은 시작하지 않았습니다.')
                        self._save(state);return
                    state['validation_result']=dict(result='fail',digest=state['verified_digest'],run_id=run['id'])
                    self._retry(state,command_output(self.store,run['id']) or run.get('error') or '');return
                if automation.recover(state,run):
                    self._save(state);return
                state.update(status='needs_model' if run.get('failure_kind') in ('quota','rate_limit') else 'paused',error=run.get('error') or 'AI 실행이 완료되지 않았습니다. 담당을 선택해 이어받을 수 있습니다.')
                self._save(state);return
            snapshot=capture(run['workspace'])
            from .parallel_reviews import keep_notes
            if state['stage']=='preparation':
                from .team_preparation import parse
                try:brief=parse(answers(self.store,run['id'],final_only=True),state['roles'])
                except ValueError as exc:
                    state.update(status='paused',error=str(exc));self._save(state);return
                from .preparation_tools import select
                try:tools=select(self.store,state['task_id'],state['revision'],state['roles'],brief['tools'],state.get('tool_candidates',[]))
                except (ValueError,OSError) as exc:
                    state.update(status='paused',error=str(exc));self._save(state);return
                state['preparation']=dict(brief,run_id=run['id'],created_at=now(),tool_selection={key:value for key,value in tools.items() if key!='manifest'})
                state['tool_manifest']=tools['manifest']
                if tools['waiting']:
                    state.update(status='paused',error='필수 도구를 사용할 수 없습니다. 준비 결과의 사유를 확인하고 도구를 준비한 뒤 재개하세요.');self._save(state);return
                if brief['question_details'] and not state.get('answers'):
                    # The AI asked for decisions: wait for the user's answers before designing.
                    state.update(stage='plan',current_run=None,status='paused',questions_pending=True,error='AI가 설계 전에 확인을 요청한 질문이 있습니다. 답변한 뒤 진행하세요.');self._save(state);return
                state.update(stage='plan',current_run=None,error=None)
                automation.manual_gate(state)
                self._save(state);return
            if state['stage']=='plan':
                state['baseline']=protected_tests(snapshot);state['plan']=answers(self.store,run['id'],12000)
                from .policies import snapshot as pinned_policy
                state['rule_baseline']=protected_rules(snapshot,(pinned_policy(self.store,state['task_id']) or {}).get('sources',[]))
                if state.get('plan_gate'):
                    state.update(status='awaiting_plan',plan_revision=state.get('plan_revision',0)+1,plan_digest=snapshot['digest'],error=None)
                    state['plan_versions'].append({'revision':state['plan_revision'],'text':state['plan'],'source':'ai','created_at':now()})
                    if automation.automatic(state) and state['plan'].strip():
                        state.update(status='running',stage='code',current_run=None,approved_plan_revision=state['plan_revision'])
                        state['plan_versions'][-1]['source']='automatic'
                        automation.event(state,'설계 자동 승인 · 작업본에서 구현 시작')
                    self._save(state);return
            elif state['stage']=='code':
                touched=sorted(k for k,v in state['baseline'].items() if snapshot['files'].get(k)!=v)
                if touched:
                    names=', '.join(touched[:10])+(' 외 %d개'%(len(touched)-10) if len(touched)>10 else '')
                    state['feedback']='기존 테스트·검증 설정이 변경되어 멈췄습니다: '+names+'\n이 파일들을 작업 시작 시점의 내용으로 되돌리고, 추가한 테스트가 있으면 새 파일로 옮기세요.'
                    remember(state,'프로그램',state['feedback'])
                    state.update(status='paused',error='기존 테스트·검증 설정이 변경되었습니다: '+names+'. 작업본을 확인하세요. 재개하면 이 파일을 되돌리고 새 테스트는 새 파일로 옮기도록 AI에게 전달합니다.');self._save(state);return
                if 'rule_baseline' in state and protected_rules(snapshot,[dict(path=k) for k in state['rule_baseline']])!={k:v for k,v in state['rule_baseline'].items() if v is not None}:
                    state.update(status='paused',error='프로젝트 규칙 파일이 변경되었습니다. 규칙은 작업 중에 바꿀 수 없습니다. 작업본을 직접 확인하세요.');self._save(state);return
                state['verified_digest']=snapshot['digest']
            elif snapshot['digest']!=state.get('verified_digest'):
                state.update(status='paused',restart_code=True,error='검증 이후 코드가 바뀌었습니다. 수정 단계부터 다시 검증하세요.');self._save(state);return
            if state['stage']=='validate':
                empty=no_tests(self.store,run['id'])
                state['validation_result']=dict(result='empty' if empty else 'pass',digest=snapshot['digest'],run_id=run['id'])
                if run.get('validation_args','').startswith('{') and 'browser_suite' in json.loads(run['validation_args']):
                    state['validation_result']['chrome_suite']=command_output(self.store,run['id']).strip()[-1500:]
                    automation.event(state,'Google Chrome 격리 시험 완료 · 검수 근거 전달')
                state['feedback']=('실행된 테스트 0건. ' if empty else '검증 명령 종료 코드 0. ')+' '.join(state['validation'])
            if state['stage']=='browser':
                report=browser_check.load(self.store,run['id'])
                if not report:raise ValueError('브라우저 확인 결과를 찾을 수 없습니다. 재개하면 다시 확인합니다.')
                state['browser']=dict(report,run_id=run['id'],digest=snapshot['digest'])
            if state['stage']=='test':
                result=self._verdict(state,run)
                if not result:return
                if result['verdict']=='fail':self._retry(state,json.dumps(result,ensure_ascii=False));return
                keep_notes(state,'test',result['findings'])
                if result['verdict']=='unverified':self.await_check(state,result);return
                state['feedback']=result['summary']
            if state['stage']=='review':
                review=self._verdict(state,run)
                if not review:return
                if review['verdict']=='fail':self._retry(state,json.dumps(review,ensure_ascii=False));return
                keep_notes(state,'review',review['findings'])
                if review['verdict']=='unverified':self.await_check(state,review);return
                state.update(status='awaiting_approval',review=review,error=None)
            else:
                following=STAGES[STAGES.index(state['stage'])+1]
                if following=='browser' and not state.get('browser_check'):following='test'
                state.update(stage=following,current_run=None,error=None)
                automation.manual_gate(state)
            self._save(state)

    def _verdict(self,state,run):
        """The AI's verdict, or None after asking once more or pausing. An unreadable answer is not a defect in the code."""
        from .parallel_reviews import parse
        try:result=parse(answers(self.store,run['id'],final_only=True))
        except (ValueError,TypeError):result=None
        asked=state.pop('asked_again',None)
        if result:return result
        if asked!=state['stage']:
            state.update(status='running',current_run=None,asked_again=state['stage'],error='판정 형식을 읽지 못해 같은 단계를 한 번 더 요청합니다.')
        else:state.update(status='paused',error='AI의 답에서 판정을 두 번 읽지 못했습니다. 코드는 되돌리지 않았습니다. 출력을 확인하고 재개하거나 담당을 바꾸세요.')
        self._save(state)

    def _failure(self,run_id):
        for line in reversed(runs.tail(self.store,run_id).splitlines()):
            try:value=json.loads(line)
            except ValueError:continue
            if isinstance(value,dict) and value.get('type')=='turn.failed':return str(value.get('error',{}).get('message',''))[:600]
        return ''

    def await_check(self,state,result):
        """One bounded evidence pass before asking the user. Never approve on their behalf."""
        if browser_followup.schedule(self,state,result):
            self._save(state);return
        state['unverified_pending']=dict(id=uuid.uuid4().hex,stage=state['stage'],digest=state['verified_digest'],result=result,created_at=now())
        state.update(status='paused',current_run=None,error=('남은 지적을 그대로 두기로 했습니다. ' if result.get('accepted_by_user') else '결함은 찾지 못했지만 ')+'AI가 확인하지 못한 항목이 '+str(len(result['unverified']))+'개 있습니다. 직접 확인한 결과를 알려 주세요.')
        self._save(state)

    def pause(self,identifier,cancel=False):
        with self.lock:
            state=detail(self.store,identifier)
            if state['status'] in ('applied','cancelled'):return state
            if state['status'] in ('applying','needs_review'):raise ValueError('반영 상태를 직접 확인하세요.')
            if cancel:state.pop('scheduled',None)
            state.update(status='cancelled' if cancel else 'paused',error='사용자가 중단했습니다.')
            self._save(state)
            from .parallel_reviews import stop
            try:stop(self,state)
            except (ValueError,OSError):pass  # the run is already finishing; its record is final either way
            if state['current_run']:
                run=runs.detail(self.store,state['current_run'])
                try:
                    if run['status'] in runs.ACTIVE:self.runner.stop_run(run['id'])
                except (ValueError,OSError):pass
            return state

    def resume(self,identifier,data):
        if set(data)-{'assignment'}:raise ValueError('재개 요청 오류')
        with self.lock:
            state=detail(self.store,identifier)
            if state.get('budget_exhausted'):raise ValueError('실행 예산이 소진되었습니다. 종료한 뒤 새 협업을 준비하세요.')
            if state['status'] not in ('paused','needs_model'):raise ValueError('일시정지된 자동 협업만 재개할 수 있습니다.')
            from .parallel_reviews import reset
            reset(self,state)
            if state['current_run']:
                old=runs.detail(self.store,state['current_run'])
                if old['status'] in runs.ACTIVE or old['id'] in self.runner.children:raise c.Conflict('이전 실행 종료를 기다리세요.')
                state['parent']=old['id'] if workspace_ready(old) else state['parent']
            if state['stage']=='preparation':
                if state.get('preparation'):
                    state['preparation_history']=(state.get('preparation_history',[])+[state['preparation']])[-8:]
                state.pop('tool_candidates',None);state.pop('tool_manifest',None);state.pop('preparation',None);state.pop('tool_report',None)
            if state.pop('restart_code',False):state['stage']='code'
            if 'assignment' in data:
                role='plan' if state['stage']=='preparation' else 'test' if state['stage'] in ('validate','browser') else state['stage'];assigned=dict(state['roles'])
                replacement=dict(data['assignment']) if isinstance(data['assignment'],dict) else data['assignment']
                if isinstance(replacement,dict) and 'additional' not in replacement and assigned[role].get('additional'):replacement['additional']=assigned[role]['additional']
                assigned[role]=replacement;state['roles']=c.roles(assigned)
            state.pop('questions_pending',None)
            state.pop('rejected_pending',None);state.pop('unverified_pending',None)  # resuming asks the AI to judge the same stage again
            state.update(status='running',current_run=None,pending_run=None,error=None)
            return self._save(state)

    def answer(self,identifier,data):
        """Save the user's answers to the questions the preparation raised; optionally continue to design.

        Later stages receive the answers. An unanswered or deferred question is never treated as approval.
        """
        if not isinstance(data,dict) or set(data)!={'answers','extra','proceed'} or type(data['proceed']) is not bool or not isinstance(data['answers'],list) or not isinstance(data['extra'],str):
            raise ValueError('답변 요청을 확인하세요.')
        with self.lock:
            state=detail(self.store,identifier)
            questions=(state.get('preparation') or {}).get('question_details') or []
            if not questions:raise ValueError('이 작업에는 답할 결정 질문이 없습니다.')
            if state['status'] in ('applied','cancelled','failed','applying','needs_review'):raise c.Conflict('끝난 자동 진행에는 답변을 저장할 수 없습니다.')
            if len(data['answers'])!=len(questions):raise c.Conflict('질문이 바뀌었습니다. 화면을 새로고침한 뒤 다시 답하세요.')
            items=[]
            for question,given in zip(questions,data['answers']):
                if not isinstance(given,dict) or set(given)!={'choice','detail'} or not isinstance(given['choice'],str) or not isinstance(given['detail'],str) or len(given['detail'])>2000:
                    raise ValueError('답변 형식을 확인하세요.')
                if given['choice'] not in ('',DEFERRED,*question['options']):raise ValueError('선택지에 없는 답입니다.')
                items.append(dict(question=question['question'],choice=given['choice'],detail=given['detail'].strip()))
            if len(data['extra'])>4000:raise ValueError('추가 지시는 4000자 이하여야 합니다.')
            if data['proceed'] and not (state['status']=='paused' and state.get('questions_pending')):raise c.Conflict('답변을 기다리는 단계가 아닙니다. 답변만 저장할 수 있습니다.')
            state['answers']=dict(items=items,extra=data['extra'].strip(),answered_at=now())
            if data['proceed']:
                state.pop('questions_pending',None)
                state.update(status='running',current_run=None,pending_run=None,error=None)
            return self._save(state)

    def plan(self,identifier,data):
        """Save or approve the exact plan version; never launch from a stale tab."""
        if set(data)!={'revision','text','approve'} or type(data['approve']) is not bool:
            raise ValueError('계획 저장 요청을 확인하세요.')
        text=c.text(data['text'],'계획',20000)
        with self.lock:
            state=detail(self.store,identifier)
            if state['status']!='awaiting_plan':raise c.Conflict('계획 확인 단계에서만 변경할 수 있습니다.')
            if c.revision(data['revision'])!=state['plan_revision']:raise c.Conflict('계획이 변경되었습니다. 최신 계획을 다시 확인하세요.')
            if data['approve']:
                run=runs.detail(self.store,state['parent'])
                if capture(run['workspace'])['digest']!=state['plan_digest']:
                    raise c.Conflict('계획 작성 후 작업본이 바뀌었습니다. 협업을 종료하고 다시 설계하세요.')
            state['plan']=text;state['plan_revision']+=1
            state['plan_versions'].append({'revision':state['plan_revision'],'text':text,'source':'approved' if data['approve'] else 'user','created_at':now()})
            if data['approve']:
                state.update(status='running',stage='code',current_run=None,approved_plan_revision=state['plan_revision'],error=None)
            return self._save(state)

    def revise(self,identifier,data):
        """The user asks for changes after verification: back to implementation with that request.

        The earlier verification and review no longer count; the change is validated, tested and
        reviewed again before it can be applied. Nothing is written to the original project.
        """
        if set(data)!={'feedback'}:raise ValueError('수정 요청 내용을 확인하세요.')
        text=c.text(data['feedback'],'수정 요청',5000)
        with self.lock:
            state=detail(self.store,identifier)
            if state['status']!='awaiting_approval':raise c.Conflict('변경 확인 단계에서만 수정을 요청할 수 있습니다.')
            self._require_runs(state,'수정 요청을')
            self._require_time(state)
            self._keep_approved(state)
            return self._send_back(state,text,'사용자 수정 요청 (검증·검수를 마친 변경에 대한 추가 요구):\n')

    def _require_runs(self,state,what):
        if state.get('budget_exhausted'):raise ValueError('실행 예산이 소진되었습니다. 종료한 뒤 새 협업을 준비하세요.')
        with self.store.connect() as db:used=db.execute('SELECT COUNT(*) FROM workspace_runs WHERE flow_id=?',(state['id'],)).fetchone()[0]
        if used>=state.get('max_runs',12):raise ValueError('남은 실행 횟수가 없어 '+what+' 진행할 수 없습니다. 종료한 뒤 새 협업을 준비하세요.')

    def _require_time(self,state):
        with self.store.connect() as db:rows=db.execute('SELECT created_at,finished_at FROM workspace_runs WHERE flow_id=?',(state['id'],)).fetchall()
        limit=state.get('max_seconds',1800);left=limit-busy_seconds(rows)
        if left<min(300,limit//4):raise ValueError('남은 실행 시간이 '+str(max(0,int(left//60)))+'분이라 수정과 재검증을 마칠 수 없습니다. 지금 변경을 반영한 뒤 새 협업에서 수정하세요.')

    def _artifact(self,identifier,kind,patch):
        folder=self.store.path.parent/'flow-artifacts';folder.mkdir(exist_ok=True)
        path=folder/(identifier+kind+'.patch');path.write_bytes(patch);path.chmod(0o600)
        return str(path)

    def _keep_approved(self,state):
        """The revision is made in the same work copy, so keep what was already verified: the user can return to it."""
        run=runs.detail(self.store,state['parent'])
        if capture(run['workspace'])['digest']!=state['verified_digest']:raise c.Conflict('확인·검증 이후 작업본이 변경되었습니다.')
        patch=patch_bytes(run)
        state['approved_version']=dict(patch_file=self._artifact(state['id'],'-approved',patch),kept_at=now(),
            values={key:state.get(key) for key in ('parent','verified_digest','review','validation_result','browser','notes')})

    def restore(self,identifier,data):
        """Give up an unfinished revision and return to the version that had passed every check."""
        if data:raise ValueError('되돌리기 요청을 확인하세요.')
        from .parallel_reviews import reset
        with self.lock:
            state=detail(self.store,identifier);kept=state.get('approved_version')
            if state['status'] not in ('paused','needs_model') or not kept:raise c.Conflict('되돌릴 수 있는 승인 대기 변경이 없습니다.')
            if state['current_run']:
                last=runs.detail(self.store,state['current_run'])
                if last['status'] in runs.ACTIVE or last['id'] in self.runner.children:raise c.Conflict('이전 실행 종료를 기다리세요.')
            reset(self,state)
            run=runs.detail(self.store,kept['values']['parent']);workspace=Path(run['workspace']);patch=Path(kept['patch_file']).read_bytes()
            lock=self.runner._file_lock('workspace-'+(run.get('workspace_key') or run['id'])+'.lock')
            if lock is None:raise c.Conflict('이 작업본의 실행을 정리 중입니다. 잠시 후 다시 시도하세요.')
            try:
                if capture(workspace)['digest']!=kept['values']['verified_digest']:
                    state['discarded_patch']=self._artifact(identifier,'-discarded',patch_bytes(run))
                    runs.git(workspace,'reset','--hard',run['base_commit'],timeout=60);runs.git(workspace,'clean','-fd',timeout=60)
                    if patch and subprocess.run(['git','-C',str(workspace),'apply','-'],input=patch,capture_output=True,timeout=60).returncode:raise ValueError('승인 대기 변경을 작업본에 되돌리지 못했습니다.')
                if capture(workspace)['digest']!=kept['values']['verified_digest']:raise ValueError('되돌린 작업본이 검증한 코드와 다릅니다. 반영할 수 없습니다.')
            finally:os.close(lock)
            for key in ('rejected_pending','unverified_pending','restart_code','asked_again','approved_version'):state.pop(key,None)
            state.update(kept['values'],status='awaiting_approval',stage='review',current_run=None,pending_run=None,error=None)
            return self._save(state)

    def settle(self,identifier,data):
        """The user's answer after an interrupted apply. Checked against the original before it is recorded."""
        if set(data)!={'result'}:raise ValueError('반영 상태를 선택하세요.')
        with self.lock:
            state=detail(self.store,identifier)
            if state['status']!='needs_review':raise c.Conflict('반영 상태 확인을 기다리는 단계가 아닙니다.')
            project=runs.detail(self.store,state['parent'])['project'];patch=state.get('patch_file')
            record=settled(data['result'],project,Path(patch).read_bytes() if patch and Path(patch).is_file() else b'')
            state['settled']=dict(record,settled_at=now())
            state.update(status={'retry':'awaiting_approval'}.get(data['result'],data['result']),error=None if data['result']!='cancelled' else '반영 상태를 확인한 뒤 사용자가 종료했습니다.')
            return self._save(state)

    def integrated(self,identifier):
        """The parent task applied this sub-task's change together with the others."""
        with self.lock:
            state=detail(self.store,identifier)
            if state['status']=='awaiting_approval':state.update(status='applied',error='분업 통합 변경으로 원본에 반영했습니다.');self._save(state)
            return state

    def _send_back(self,state,text,heading):
        from .parallel_reviews import reset
        reset(self,state)
        state.setdefault('revisions',[]).append({'text':text,'created_at':now(),'digest':state.get('verified_digest')})
        state['revisions']=state['revisions'][-20:]
        remember(state,'사용자',text[:2000])
        state.update(status='running',stage='code',current_run=None,pending_run=None,review=None,verified_digest=None,
                     failure_fingerprints=[],feedback=heading+text,error=None)
        return self._save(state)

    def confirm(self,identifier,data):
        """The user's own check of the items the AI could not verify.

        All fine: the flow continues as if that stage had passed, and the record keeps who checked what.
        Any problem: back to implementation with the notes. Valid only for the exact code that was judged.
        """
        if set(data)!={'pending','items'} or not isinstance(data['items'],list):raise ValueError('확인 결과를 확인하세요.')
        with self.lock:
            state=detail(self.store,identifier);pending=state.get('unverified_pending')
            if state['status']!='paused' or not pending:raise c.Conflict('직접 확인을 기다리는 단계가 아닙니다.')
            if data['pending']!=pending['id'] or len(data['items'])!=len(pending['result']['unverified']):raise c.Conflict('확인할 항목이 바뀌었습니다. 화면을 새로고침한 뒤 다시 확인하세요.')
            items=[]
            for entry,given in zip(pending['result']['unverified'],data['items']):
                if not isinstance(given,dict) or set(given)!={'result','note'} or given['result'] not in ('ok','problem') or not isinstance(given['note'],str) or len(given['note'])>2000:
                    raise ValueError('모든 항목의 확인 결과를 고르세요.')
                if given['result']=='problem' and not given['note'].strip():raise ValueError('문제가 있는 항목에는 어떤 문제인지 적어 주세요.')
                items.append(dict(item=entry['item'],result=given['result'],note=given['note'].strip()))
            problems=[i for i in items if i['result']=='problem']
            if problems or pending['stage']=='test':self._require_runs(state,'다음 단계를')
            if capture(runs.detail(self.store,state['parent'])['workspace'])['digest']!=pending['digest']:
                raise c.Conflict('검수 이후 작업본이 변경되었습니다. 재개해서 다시 검증하세요.')
            state['confirmations']=(state.get('confirmations',[])+[dict(stage=pending['stage'],digest=pending['digest'],items=items,confirmed_at=now())])[-20:]
            state.pop('unverified_pending')
            if problems:
                return self._send_back(state,'\n'.join('- '+i['item']+': '+i['note'] for i in problems),'사용자 수정 요청 (직접 확인에서 발견한 문제):\n')
            if pending['stage']=='test':
                state.update(stage='review',status='running',feedback=pending['result']['summary'],error=None)
            else:state.update(status='awaiting_approval',review=dict(pending['result'],approved=True,confirmed_by_user=True),error=None)
            return self._save(state)

    def accept(self,identifier,data):
        """The user leaves the AI's remaining findings as they are, after the automatic corrections ended.

        Only for a judgement of the test or review AI on exactly this code, whose validation command did not
        fail. The independent review still runs after an accepted test, and applying stays a separate step.
        """
        if set(data)!={'pending'}:raise ValueError('그대로 진행할 지적을 확인하세요.')
        with self.lock:
            state=detail(self.store,identifier);pending=state.get('rejected_pending')
            if state['status']!='paused' or not pending:raise c.Conflict('남은 지적을 그대로 두고 진행할 수 있는 단계가 아닙니다.')
            if data['pending']!=pending['id']:raise c.Conflict('남은 지적이 바뀌었습니다. 화면을 새로고침한 뒤 다시 확인하세요.')
            if validation_result(state) not in ('pass','empty'):raise c.Conflict('검증 명령을 통과하지 못한 코드는 그대로 진행할 수 없습니다.')
            for attempt in state['attempts']:
                if attempt['run_id'] in self.runner.children:raise c.Conflict('이전 실행 종료를 기다리세요.')
            if pending['stage']=='test':
                # Starting a review that cannot finish would close the flow and lose this choice.
                with self.store.connect() as db:used=db.execute('SELECT created_at,finished_at FROM workspace_runs WHERE flow_id=?',(identifier,)).fetchall()
                if len(used)+len(c.members(state['roles']['review']))>state.get('max_runs',12):raise ValueError('남은 실행 횟수가 부족해 검수를 진행할 수 없습니다. 종료한 뒤 새 협업을 준비하세요.')
                if busy_seconds(used)+60>state.get('max_seconds',1800):raise ValueError('남은 실행 시간이 부족해 검수를 진행할 수 없습니다. 종료한 뒤 새 협업을 준비하세요.')
            if capture(runs.detail(self.store,state['parent'])['workspace'])['digest']!=pending['digest']:
                raise c.Conflict('검수 이후 작업본이 변경되었습니다. 재개해서 다시 검증하세요.')
            from .parallel_reviews import keep_notes,reset
            reset(self,state)
            result=dict(pending['result'],accepted_by_user=True)
            findings=result['findings'] or [dict(title=result['summary'][:200] or '판정 이유 없음',file='파일 지정 없음',severity='medium',evidence=result['summary'],reproduction='')]
            keep_notes(state,pending['stage'],findings,accepted=True)
            state['acceptances']=(state.get('acceptances',[])+[dict(stage=pending['stage'],digest=pending['digest'],titles=[f['title'] for f in findings],accepted_at=now())])[-20:]
            remember(state,'사용자','다음 지적은 고치지 않고 그대로 두기로 결정: '+' / '.join(f['title'] for f in findings)[:1800])
            for key in ('rejected_pending','restart_code'):state.pop(key,None)
            if result['unverified']:self.await_check(state,result);return state
            if pending['stage']=='test':state.update(stage='review',status='running',current_run=None,pending_run=None,feedback=result['summary'],error=None)
            else:state.update(status='awaiting_approval',current_run=None,review=dict(result,approved=True),error=None)
            return self._save(state)

    def diff(self,identifier):
        state=detail(self.store,identifier)
        if not state['parent']:raise ValueError('작업본이 아직 없습니다.')
        run=runs.detail(self.store,state['parent']);snapshot=capture(run['workspace'])
        patch=patch_bytes(run)
        if capture(run['workspace'])['digest']!=snapshot['digest']:raise c.Conflict('비교 중 작업본이 변경되었습니다. 다시 확인하세요.')
        return {'patch':patch.decode('utf-8','replace'),'digest':snapshot['digest'],'workspace':run['workspace']}

    def control(self,identifier,action,data):
        with self.lock:
            state=detail(self.store,identifier)
            if action=='undo':return automation.undo(self,state,data)
            automation.check_criteria(state,data)
            return self._save(state)

    def apply(self,identifier,data):
        if set(data)!={'digest'}:raise ValueError('확인한 변경 내용의 검증값이 필요합니다.')
        with self.lock:
            state=detail(self.store,identifier)
            if state['status']=='applied':return state
            if state['status']!='awaiting_approval':raise ValueError('검증·검수 완료 후 반영할 수 있습니다.')
            if not automation.ready(state):raise c.Conflict('모든 완료 조건의 검증 여부를 확인하세요.')
            run=runs.detail(self.store,state['parent']);project=Path(run['project'])
            lockfile=self.store.path.parent/('apply-'+hashlib.sha256(str(project).encode()).hexdigest()+'.lock')
            fd=os.open(lockfile,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
            try:
                try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise c.Conflict('이 프로젝트에 다른 결과를 반영 중입니다.')
                with self.store.connect() as db:
                    if db.execute("SELECT 1 FROM workspace_runs WHERE project=? AND status IN ('preparing','running','stopping')",(str(project),)).fetchone():raise c.Conflict('프로젝트의 실행을 종료한 뒤 반영하세요.')
                snapshot=capture(run['workspace'])
                if snapshot['digest']!=state.get('verified_digest') or data['digest']!=snapshot['digest']:raise c.Conflict('확인·검증 이후 작업본이 변경되었습니다.')
                if runs.git(project,'rev-parse','HEAD')!=run['base_commit'] or runs.git(project,'status','--porcelain',*UNTOUCHED):raise c.Conflict('원본에 새 커밋·수정이 있습니다. 자동으로 덮어쓰지 않습니다.')
                patch=patch_bytes(run)
                if capture(run['workspace'])['digest']!=snapshot['digest']:raise c.Conflict('패치 준비 중 작업본이 변경되었습니다. 다시 검증하세요.')
                if not patch:state.update(status='applied',error='반영할 변경이 없습니다.');return self._save(state)
                artifact=Path(self._artifact(identifier,'',patch))
                command=['git','-c','core.hooksPath=/dev/null','-C',str(project),'apply','--index']
                checked=subprocess.run(command+['--check',str(artifact.resolve())],capture_output=True,timeout=15)
                if checked.returncode:raise c.Conflict('원본과 변경 내용이 맞지 않습니다. 직접 확인하세요.')
                state.update(status='applying',patch_file=str(artifact));self._save(state)
                try:result=subprocess.run(command+[str(artifact.resolve())],capture_output=True,timeout=30)
                except (OSError,subprocess.TimeoutExpired):
                    state.update(status='needs_review',error='반영 완료 여부를 확인하지 못했습니다. 원본과 보관된 패치를 확인하세요.');return self._save(state)
                if result.returncode==0:
                    state['applied_sha256']=hashlib.sha256(patch).hexdigest()
                    state['applied_tree']=runs.git(project,'write-tree')
                state.update(status='applied' if result.returncode==0 else 'needs_review',error=None if result.returncode==0 else '반영에 실패했습니다. 원본 상태와 보관된 패치를 확인하세요.')
                return self._save(state)
            finally:os.close(fd)

    def _loop(self):
        from .polling import guarded
        while not self.stopping.wait(.5):guarded('workflow',self._poll)

    def _poll(self):
            with self.store.connect() as db:ids=[r['id'] for r in db.execute("SELECT id FROM workspace_flows WHERE status IN ('running','waiting_capacity')")]
            for identifier in ids:
                if self.stopping.is_set():return
                try:self.tick(identifier)
                except Exception as exc:
                    try:
                        with self.lock:
                            state=detail(self.store,identifier)
                            from .parallel_reviews import stop
                            try:stop(self,state)
                            except Exception:pass
                            state.update(status='paused',error=str(exc)[:600]);self._save(state)
                    except Exception as inner:
                        import sys
                        print('workflow poll error:',identifier,repr(inner),file=sys.stderr,flush=True)

    def stop(self):
        self.stopping.set()
        if self.thread.is_alive():self.thread.join(timeout=5)
        with self.store.connect() as db:ids=[r['id'] for r in db.execute("SELECT id FROM workspace_flows WHERE status IN ('running','waiting_capacity')")]
        for identifier in ids:
            try:
                if not detail(self.store,identifier).get('scheduled'):self.pause(identifier)
            except Exception:pass  # startup recovery pauses anything left active

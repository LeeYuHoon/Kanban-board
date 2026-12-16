"""Grant-protected remote DAG worktrees; immutable patch export for Main integration."""
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
from . import collaboration as c, executions as runs, policies, workflows
from .policy_import import digest
from .store import now
from .workspace_artifacts import capture, patch_bytes

MAX_PATCH=128*1024
CHILD_GOAL=24000  # a node goal, its file scope and the feedback of a repair


def prepare(service,data):
    fields={'task_id','board_id','base_commit','patches','title','goal','roles','policy'}
    if set(data)!=fields:raise ValueError('원격 분업 준비 항목 오류')
    identifier=c.identifier(data['task_id']);c.identifier(data['board_id']);c.roles(data['roles'])
    c.text(data['title'],'하위 작업',120);c.text(data['goal'],'목표',CHILD_GOAL)
    if not isinstance(data['base_commit'],str) or not re.fullmatch('[0-9a-f]{40,64}',data['base_commit']):raise ValueError('원격 Git 기준점 오류')
    if not isinstance(data['patches'],list) or len(data['patches'])>8:raise ValueError('선행 변경 목록 오류')
    patches=[]
    for value in data['patches']:
        try:patch=base64.b64decode(value,validate=True)
        except (ValueError,TypeError):raise ValueError('선행 변경 인코딩 오류') from None
        patches.append(patch)
    if sum(map(len,patches))>MAX_PATCH:raise ValueError('원격 분업 선행 변경은 128KiB 이하로 나누세요.')
    policy=data['policy']
    if not isinstance(policy,dict) or not isinstance(policy.get('body'),str) or digest(policy['body'])!=policy.get('sha256') or policy.get('hard_policy')!=policies.HARD_POLICY:raise ValueError('공통 규칙 해시·강제 정책 오류')
    request=json.dumps(data,sort_keys=True)
    with service.store.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS remote_graph_preparations(id TEXT PRIMARY KEY,request TEXT NOT NULL,document TEXT NOT NULL)')
        old=db.execute('SELECT request,document FROM remote_graph_preparations WHERE id=?',(identifier,)).fetchone()
        if old:
            if old[0]!=request:raise c.Conflict('같은 원격 분업 ID의 준비 내용이 다릅니다.')
            state=json.loads(old[1])
            if state['status']!='ready':raise ValueError('원격 작업본 준비가 중단되었습니다. 새 분업 계획으로 재시도하세요.')
            return state
        board=db.execute('SELECT directory,device_id FROM boards WHERE id=?',(data['board_id'],)).fetchone()
        if not board or board['device_id']:raise ValueError('원격 컴퓨터에 등록된 로컬 프로젝트를 선택하세요.')
        root=Path(board['directory']).resolve(strict=True)
        # Fail before creating a worktree if this computer lacks the shared commit.
        if runs.git(root,'rev-parse',data['base_commit']+'^{commit}').strip()!=data['base_commit']:raise ValueError('컴퓨터 간 Git 기준점이 다릅니다.')
        db.execute('INSERT INTO remote_graph_preparations VALUES (?,?,?)',(identifier,request,json.dumps(dict(status='preparing'))))
    workspace=service.store.path.resolve().parent/'remote-graphs'/identifier
    workspace.parent.mkdir(parents=True,exist_ok=True)
    runs.git(root,'-c','core.hooksPath=/dev/null','worktree','add','--detach',str(workspace),data['base_commit'],timeout=60)
    for patch in patches:
        if not patch:continue
        result=subprocess.run(['git','-C',str(workspace),'apply','--index','-'],input=patch,capture_output=True,timeout=20)
        if result.returncode:raise ValueError('원격 선행 변경 통합 충돌')
    if patches:runs.git(workspace,'-c','core.hooksPath=/dev/null','-c','commit.gpgsign=false','-c','user.name=Workspace','-c','user.email=workspace@local.invalid','commit','--allow-empty','-m','Approved dependency outputs')
    board=service.store.create_board(data['title'],str(workspace),origin='internal')
    task=c.create(service.store,dict(id=identifier,board_id=board['id'],title=data['title'],goal=data['goal'],roles=data['roles']),goal_limit=CHILD_GOAL)
    with service.store.connect() as db:
        db.execute('INSERT INTO task_policies VALUES (?,?,?)',(identifier,json.dumps(policy,ensure_ascii=False),now()))
        state=dict(status='ready',board=board,task=task)
        db.execute('UPDATE remote_graph_preparations SET document=? WHERE id=?',(json.dumps(state,ensure_ascii=False),identifier))
    return state


def export(service,flow_id):
    state=workflows.detail(service.store,flow_id)
    if state['status']!='awaiting_approval' or state.get('review',{}).get('approved') is not True:raise ValueError('원격 하위 검증·검수 완료를 기다리세요.')
    run=runs.detail(service.store,state['parent'])
    before=capture(run['workspace'])['digest']
    if before!=state.get('verified_digest'):raise c.Conflict('원격 검수 후 작업본이 변경되었습니다.')
    patch=patch_bytes(run)
    if len(patch)>MAX_PATCH:raise ValueError('원격 분업 변경은 128KiB 이하로 나누세요.')
    if capture(run['workspace'])['digest']!=before:raise c.Conflict('원격 변경을 내보내는 중 작업본이 변경되었습니다.')
    return dict(patch=base64.b64encode(patch).decode(),sha256=hashlib.sha256(patch).hexdigest(),flow_id=flow_id,verified_digest=before)

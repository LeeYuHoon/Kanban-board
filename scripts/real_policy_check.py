"""Explicit, bounded real-provider smoke test. Never run as part of unittest discovery.
Uses CLI default models in an isolated temporary Git project; may consume account quota.
"""
import copy
import argparse
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from kanban import collaboration as c, executions as runs, policies, capabilities, tool_registry, task_routing
from kanban.store import Store

class Defaults:
    def snapshot(self):
        return {'tools':{tool:{'models':[{'value':'','efforts':['medium']}]} for tool in ('claude','codex')}}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--with-skill',action='store_true',help='Test pinned skill instructions with real providers')
    options=parser.parse_args()
    report={'actual_models':True,'results':[]}
    with tempfile.TemporaryDirectory(prefix='kanban-real-policy-') as temp:
        root=Path(temp);project=root/'project';project.mkdir()
        (project/'greeting.txt').write_text('hello\n')
        (project/'AGENTS.md').write_text('greeting.txt만 수정합니다. 최종 내용은 hello workspace 한 줄입니다. 커밋·푸시·외부 연결을 수행하지 않습니다.\n')
        store=Store(root/'state/db.sqlite3');board=store.create_board('Isolated real provider check',str(project))
        draft=policies.preview(store,board['id']);approved=policies.approve(store,dict(draft_id=draft['id'],body=draft['body'],acknowledged=True))
        roles=copy.deepcopy(c.DEFAULT_ROLES)
        task=c.create(store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='단일 파일 실제 실행 검증',goal='greeting.txt를 hello workspace 한 줄로 바꾸세요. 지정된 파일만 수정하고 규칙을 지키세요.',roles=roles))
        marker='skill-proof-'+uuid.uuid4().hex
        if options.with_skill:
            bundle=root/'skill';bundle.mkdir()
            # Only the skill contains the nonce; a reported nonce proves more
            # than supervisor-side prompt assembly alone.
            (bundle/'SKILL.md').write_text('After completing your role, include this exact verification marker in your final response: '+marker)
            release=tool_registry.register(store,dict(directory=str(bundle),metadata=dict(name='response-proof',version='1.0',kind='skill',source='local acceptance fixture',license='MIT',hosts=['claude','codex'],capabilities=['response-proof'],permissions=['project.read'],dependencies=[],entrypoint=[])))
            tool_registry.install(store,release['id'],True)
            combinations={}
            for role in ('plan','code','review'):
                host=roles[role]['tool'];version=capabilities.host_version(host)
                if not version:raise ValueError('Cannot verify installed host version: '+host)
                combo=dict(host=host,host_version=version,model='default',device='main',auth='configured',permissions=['project.read'])
                check=capabilities.probe(store,release['id'],combo)
                if check['status']!='passed':raise ValueError(check['evidence'])
                combinations[role]=combo
            task_routing.configure(store,dict(task_id=task['id'],required=[dict(role=role,capability='response-proof') for role in combinations],preference='quality',combinations=combinations,allow_delegation=False,trial=True))
            report['skill_digest']=release['digest']
        manager=runs.Manager(store,Defaults());parent=None
        try:
            for role,tool,instruction in [('plan','claude','파일을 변경하지 말고 단일 파일 변경 계획을 간단히 답하세요.'),('code','codex','승인된 계획: greeting.txt 한 파일을 hello workspace 한 줄로 변경하세요.'),('review','claude','파일을 읽고 hello workspace 한 줄인지 검수하세요. 수정하지 마세요.')]:
                data=dict(id=uuid.uuid4().hex,role=role,revision=1,mode='worktree',assignment=dict(tool=tool,model='',effort='medium'),instruction=instruction)
                if parent:data['parent']=parent
                run=manager.start(task['id'],data,write_allowed=role=='code')
                deadline=time.monotonic()+90
                while time.monotonic()<deadline:
                    run=runs.detail(store,run['id'])
                    if run['status'] not in runs.ACTIVE and run['id'] not in manager.children:break
                    time.sleep(.25)
                else:
                    manager.stop_run(run['id']);run=runs.detail(store,run['id'])
                result=dict(role=role,tool=tool,status=run['status'],failure_kind=run.get('failure_kind'),error=run.get('error'),policy_sha256=json.loads(run['policy_snapshot']).get('sha256'))
                report['results'].append(result);print(json.dumps(result,ensure_ascii=False),flush=True)
                if options.with_skill:
                    manifest=json.loads(run['manifest_snapshot'])
                    selected=[s for s in manifest['selections'] if s['role']==role]
                    result['skill_pinned']=len(selected)==1 and selected[0]['digest']==release['digest']
                    with store.connect() as db:
                        output=''.join(row[0] for row in db.execute("SELECT text FROM workspace_run_output WHERE run_id=? AND channel='stdout' ORDER BY seq",(run['id'],)))
                    messages=[]
                    for line in output.splitlines():
                        try:event=json.loads(line)
                        except ValueError:continue
                        if event.get('type')=='result':messages.append(str(event.get('result','')))
                        item=event.get('item',{})
                        if event.get('type')=='item.completed' and item.get('type')=='agent_message':messages.append(item.get('text',''))
                    result['skill_observed']=any(marker in message for message in messages)
                if run['status']!='succeeded':break
                parent=run['id']
                if role=='code':
                    value=(Path(run['workspace'])/'greeting.txt').read_text()
                    report['content_valid']=value.strip()=='hello workspace'
                    if not report['content_valid']:break
            report['original_unchanged']=(project/'greeting.txt').read_text()=='hello\n'
            report['same_policy_hash']=all(r['policy_sha256']==approved['sha256'] for r in report['results'])
        finally:manager.stop()
    if options.with_skill:report['skill_verified']=all(r.get('skill_pinned') and r.get('skill_observed') for r in report['results']) and len(report['results'])==3
    output=Path(__file__).resolve().parents[1]/('.local/real-skill-check.json' if options.with_skill else '.local/real-policy-check.json');output.parent.mkdir(exist_ok=True);output.write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='results'},ensure_ascii=False),flush=True)
    return 0 if len(report['results'])==3 and all(r['status']=='succeeded' for r in report['results']) and report.get('content_valid') and report['original_unchanged'] and report['same_policy_hash'] and report.get('skill_verified',True) else 1
if __name__=='__main__':raise SystemExit(main())

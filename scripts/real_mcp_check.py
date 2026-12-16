"""Real Ollama/Codex/Claude calls to an explicitly pinned sandboxed MCP server."""
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from kanban import collaboration as c, executions as r, tool_registry as registry, capabilities as cap, task_routing
from kanban.model_catalog import ollama_models
from kanban.workspace_artifacts import answers
from kanban.store import Store
from tests.test_mcp_runtime import SERVER


def main():
    local=ollama_models();model=next(m for m in local['models'] if m['value']=='qwen3:4b')
    class Catalog:
        def snapshot(self):return {'tools':{'ollama':local,**{host:{'models':[{'value':'','efforts':['medium']}]} for host in ('claude','codex')}}}
    report={'actual_models':True,'results':[]}
    with tempfile.TemporaryDirectory(prefix='kanban-real-mcp-') as temp:
        root=Path(temp);project=root/'project';project.mkdir();(project/'README.md').write_text('MCP fixture, no answer stored here.\n')
        source=root/'bundle';source.mkdir();nonce='MCP_PROOF_'+uuid.uuid4().hex
        (source/'server.py').write_text('VALUE='+repr(nonce)+'\n'+SERVER)
        store=Store(root/'state/db.sqlite3');board=store.create_board('Real MCP acceptance',str(project))
        release=registry.register(store,dict(directory=str(source),metadata=dict(name='proof-server',version='1',kind='mcp',source='local reviewed acceptance fixture',license='MIT',hosts=['ollama','codex','claude'],capabilities=['proof'],permissions=['project.read'],dependencies=[],entrypoint=['python3','server.py'])))
        registry.install(store,release['id'],True)
        roles=dict(plan=dict(tool='ollama',model=model['value'],effort=model['efforts'][0]),code=dict(tool='codex',model='',effort='medium'),test=dict(tool='codex',model='',effort='medium'),review=dict(tool='claude',model='',effort='medium'))
        task=c.create(store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='MCP real tool call',goal='Call the connected MCP proof_value tool and report its exact returned value. Do not infer the value or inspect source files. Do not call try_write.',roles=roles))
        combinations={}
        for role in ('plan','code','review'):
            assignment=roles[role];combo=dict(host=assignment['tool'],host_version=cap.host_version(assignment['tool']),model=assignment['model'] or 'default',device='main',auth='not-required' if assignment['tool']=='ollama' else 'configured',permissions=['project.read'])
            probe=cap.probe(store,release['id'],combo)
            if probe['status']!='passed':raise ValueError(probe['evidence'])
            combinations[role]=combo
        task_routing.configure(store,dict(task_id=task['id'],required=[dict(role=role,capability='proof') for role in combinations],preference='quality',combinations=combinations,allow_delegation=False,trial=True))
        runner=r.Manager(store,Catalog())
        try:
            for role in ('plan','code','review'):
                run=runner.start(task['id'],dict(id=uuid.uuid4().hex,revision=1,role=role,mode='worktree'),write_allowed=False)
                deadline=time.monotonic()+240
                while time.monotonic()<deadline:
                    run=r.detail(store,run['id'])
                    if run['status'] not in r.ACTIVE and run['id'] not in runner.children:break
                    time.sleep(.2)
                else:runner.stop_run(run['id']);run=r.detail(store,run['id'])
                with store.connect() as db:journal=''.join(row[0] for row in db.execute('SELECT text FROM workspace_run_output WHERE run_id=? ORDER BY seq',(run['id'],)))
                called=('mcp_tool_call' in journal if run['tool']=='codex' else 'mcp__tool_' in journal if run['tool']=='claude' else 'tool_call' in journal)
                result=dict(tool_call_verified=called,host=run['tool'],status=run['status'],answer_verified=nonce in answers(store,run['id']),error=run.get('error'))
                report['results'].append(result);print(json.dumps(result),flush=True)
                if not result['answer_verified']:
                    with store.connect() as db:result['diagnostic']=''.join(row[0] for row in db.execute('SELECT text FROM workspace_run_output WHERE run_id=? ORDER BY seq',(run['id'],)))[-18000:]
        finally:runner.stop()
    report['passed']=len(report['results'])==3 and all(v['status']=='succeeded' and v['answer_verified'] and v['tool_call_verified'] for v in report['results'])
    output=Path(__file__).resolve().parents[1]/'.local/real-mcp-check.json';output.write_text(json.dumps(report,indent=2));print(json.dumps({'passed':report['passed']}),flush=True)
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())

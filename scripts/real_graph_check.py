"""Real Claude/Codex DAG acceptance with intentional integration failure.

Uses account quota. Only a temporary two-file project is modified.
With --review-defect the validator checks only positivity. The reviewer must catch the wrong sum.
With --autonomous the product must assign the correction without help from this script.
"""
import argparse
import copy
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.real_policy_check import Defaults
from kanban import collaboration as c, executions as r, workflows as w, task_graph as g, policies
from kanban.store import Store


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--review-defect',action='store_true')
    mode.add_argument('--autonomous',action='store_true')
    args=parser.parse_args()
    review_defect=args.review_defect
    report={'actual_models':True,'integration_failure_observed':False}
    with tempfile.TemporaryDirectory(prefix='kanban-real-graph-') as temp:
        root=Path(temp);project=root/'project';project.mkdir()
        for name in ('a.txt','b.txt'):(project/name).write_text('0\n')
        (project/'AGENTS.md').write_text('Modify only the file assigned to the current node. Never edit tests or other files. Do not commit, push, or access the network. Use the latest repair feedback when present.')
        store=Store(root/'state/db.sqlite3');board=store.create_board('Real DAG acceptance',str(project))
        draft=policies.preview(store,board['id']);policies.approve(store,dict(draft_id=draft['id'],body=draft['body'],acknowledged=True))
        task=c.create(store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='Two-file integration acceptance',goal='Integrate two assigned integer files. The final sum must equal 42. Independently verify the integrated result.',roles=copy.deepcopy(c.DEFAULT_ROLES)))
        runner=r.Manager(store,Defaults());runner.configure({'parallelism':2});flows=w.Engine(store,runner);graphs=g.Engine(store,runner,flows)
        nodes=[dict(id=key,title='Node '+key,goal='Write '+str(value)+' followed by one newline to '+key+'.txt only.',files=[key+'.txt'],depends_on=[],validation=['python3','-c',"assert int(open('"+key+".txt').read())>0"]) for key,value in [('a',20),('b',21)]]
        check="assert int(open('a.txt').read())+int(open('b.txt').read())"+('>0' if review_defect else '==42')
        if args.autonomous:check+=", 'b.txt: expected sum 42 with the fixed first value 20'"
        graph=graphs.create(dict(task_id=task['id'],nodes=nodes,validation=['python3','-c',check],max_parallel=2,max_replans=1,max_seconds=1800))
        graphs.start(graph['id'],autonomous=args.autonomous);deadline=time.monotonic()+1500;last=None
        try:
            while time.monotonic()<deadline:
                state=g.detail(store,graph['id'])
                for node in state['nodes']:
                    if not node['flow_id']:continue
                    flow=w.detail(store,node['flow_id'])
                    if args.autonomous and flow['status'] not in (*w.ACTIVE,'awaiting_approval','applied'):
                        report['blocked']=dict(node=node['id'],status=flow['status'],error=flow.get('error'))
                        break
                    if flow['status']=='awaiting_plan':
                        plan=node['goal']+' Do not modify other files. Run the specified validation.'
                        if node.get('feedback'):plan+=' Latest correction overrides the initial value: '+node['feedback']
                        flows.plan(flow['id'],dict(revision=flow['plan_revision'],text=plan,approve=True))
                    elif flow['status'] in w.ACTIVE:flows.tick(flow['id'])
                if report.get('blocked'):break
                graphs.tick(graph['id']);state=g.detail(store,graph['id'])
                if args.autonomous:
                    report['integration_failure_observed']=[r['node'] for r in state.get('repairs',[])]==['b']
                    if state['status']=='integration_failed':break
                progress=(state['status'],tuple((n['id'],n['status']) for n in state['nodes']))
                if progress!=last:print(json.dumps(dict(status=state['status'],nodes=progress[1],error=state.get('error'))),flush=True);last=progress
                if state['status']=='integration_failed' and not report['integration_failure_observed']:
                    report['first_error']=state.get('error') or ''
                    if review_defect and not report['first_error'].startswith('통합 독립 검수가 승인하지 않았습니다.'):
                        break
                    report['integration_failure_observed']=True
                    graphs.reassign(graph['id'],'b','The integrated sum was 41. Correct b.txt to 22 followed by one newline. Keep a.txt unchanged.')
                elif state['status']=='awaiting_apply':
                    if not report['integration_failure_observed']:break
                    report['original_unchanged_before_apply']=all((project/(key+'.txt')).read_text()=='0\n' for key in ('a','b'))
                    evidence=graphs.diff(graph['id']);state=graphs.apply(graph['id'],evidence['digest']);break
                elif state['status'] not in ('running','validating','reviewing'):break
                time.sleep(.2)
            else:graphs.pause(graph['id'],cancel=True);state=g.detail(store,graph['id'])
            report.update(status=state['status'],error=state.get('error'),replans=state['replans'],content_valid=(project/'a.txt').read_text().strip()=='20' and (project/'b.txt').read_text().strip()=='22')
            with store.connect() as db:
                report['runs']=[dict(row) for row in db.execute('SELECT role,tool,status FROM workspace_runs ORDER BY created_at')]
        finally:graphs.stop();flows.stop();runner.stop()
    report['passed']=report['status']=='applied' and report['content_valid'] and report['integration_failure_observed'] and report.get('original_unchanged_before_apply',False)
    filename='real-graph-review-defect.json' if review_defect else 'real-graph-check.json'
    if args.autonomous:filename='real-graph-autonomous.json'
    output=Path(__file__).resolve().parents[1]/'.local'/filename
    output.write_text(json.dumps(report,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='runs'}),flush=True)
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())

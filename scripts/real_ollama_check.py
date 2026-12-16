"""Real local Ollama acceptance; modifies only a temporary repository."""
import argparse
import copy
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kanban import collaboration as c, executions as runs, policies, workflows
from kanban.workspace_artifacts import answers
from kanban.store import Store
from kanban.model_catalog import ollama_models


def context_check(model, effort):
    """Long and dense prompts arrive whole. The dense one takes longer than two minutes on an M-series Mac."""
    import contextlib, io, os
    from unittest.mock import patch
    from kanban import ollama_worker as worker
    secret = 'K' + uuid.uuid4().hex[:8]
    question = '\nReply with only the secret code stated at the very beginning.'
    cases = dict(long='The secret code is %s.\n' % secret + '\n'.join('줄 %d: 이것은 채우기 문장입니다.' % i for i in range(1200)) + question,
                 dense='The secret code is %s.\n' % secret + ' '.join(uuid.uuid4().hex for _ in range(1100)) + question)
    results = []
    for name, text in cases.items():
        sizes, original = [], worker.request
        def request(path, body, port=11434):
            if path == '/api/chat': sizes.append(body['options']['num_ctx'])
            return original(path, body, port)
        started = time.monotonic()
        with tempfile.TemporaryDirectory() as folder, patch.object(worker, 'request', request), patch.object(worker.sys, 'stdin', io.StringIO(text)), patch.object(worker.Path, 'cwd', return_value=Path(folder)), contextlib.redirect_stdout(io.StringIO()) as output:
            error = None
            try: worker.run(model, effort, 'read')
            except ValueError as exc: error = str(exc)
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        answer = ''.join(e['item']['text'] for e in events if e.get('item', {}).get('type') == 'agent_message')
        item = dict(case=name, seconds=round(time.monotonic()-started, 1), contexts=sizes, error=error, answer_chars=len(answer),
                    secret_found=secret in answer, usage=next((e.get('usage') for e in events if e['type'] == 'turn.completed'), None))
        results.append(item); print(json.dumps(item, ensure_ascii=False), flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', default='qwen3:4b')
    parser.add_argument('--context', action='store_true', help='only check long prompts')
    options = parser.parse_args()
    catalog=ollama_models()
    selected=next((m for m in catalog['models'] if m['value']==options.model),None)
    if not selected:raise ValueError('The requested model is not installed.')
    effort='off' if 'off' in selected['efforts'] else selected['efforts'][0]

    if options.context:
        results=context_check(options.model,effort)
        return 0 if all(r['error'] is None and r['secret_found'] for r in results) else 1

    class Catalog:
        def snapshot(self):
            return {'tools': {'ollama': catalog}}

    report = {'actual_model': options.model, 'catalog_effort':effort,'runs': []}
    with tempfile.TemporaryDirectory(prefix='kanban-real-ollama-') as temp:
        root = Path(temp); project = root/'project'; project.mkdir()
        (project/'answer.txt').write_text('0\n')
        nonce = 'LOCAL_RULE_' + uuid.uuid4().hex[:12]
        (project/'AGENTS.md').write_text('Only modify answer.txt. Its required content is 42 followed by one newline. Include '+nonce+' in every final response. Never change any other file.')
        store = Store(root/'state/db.sqlite3')
        board = store.create_board('Real Ollama acceptance', str(project))
        draft = policies.preview(store, board['id'])
        policy = policies.approve(store, dict(draft_id=draft['id'], body=draft['body'], acknowledged=True))
        roles = {role:dict(tool='ollama',model=options.model,effort=effort) for role in c.ROLES}
        task = c.create(store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='Local model acceptance', goal='Read the approved rules and update answer.txt to the required content using the file tools.', roles=roles))
        runner = runs.Manager(store, Catalog())
        parent = None
        try:
            for role, instruction in [('plan','Read the rules and answer.txt. Describe the change without editing.'),('code','Implement the approved one-file change using write_file.'),('review','Read answer.txt and independently verify its exact content. Do not edit.')]:
                request = dict(id=uuid.uuid4().hex, role=role, revision=1, mode='worktree', assignment=roles[role], instruction=instruction)
                if parent: request['parent'] = parent
                run = runner.start(task['id'], request, write_allowed=role=='code')
                deadline = time.monotonic()+240
                while time.monotonic()<deadline:
                    run = runs.detail(store, run['id'])
                    if run['status'] not in runs.ACTIVE and run['id'] not in runner.children: break
                    time.sleep(.2)
                else:
                    runner.stop_run(run['id']);run=runs.detail(store,run['id'])
                with store.connect() as db:
                    output=''.join(row[0] for row in db.execute("SELECT text FROM workspace_run_output WHERE run_id=? AND channel='stdout' ORDER BY seq",(run['id'],)))
                events=[]
                for line in output.splitlines():
                    try: events.append(json.loads(line))
                    except ValueError: pass
                item=dict(role=role,status=run['status'],error=run.get('error'),policy_hash=json.loads(run['policy_snapshot'])['sha256'],rule_observed=nonce in answers(store,run['id']),tool_calls=[e['item']['name'] for e in events if e.get('item',{}).get('type')=='tool_call'],usage=next((e.get('usage') for e in events if e.get('type')=='turn.completed'),None))
                report['runs'].append(item);print(json.dumps(item),flush=True)
                if run['status']!='succeeded':break
                parent=run['id']
            report['content_valid']=bool(parent) and (Path(runs.detail(store,parent)['workspace'])/'answer.txt').read_text()=='42\n'
            report['original_unchanged']=(project/'answer.txt').read_text()=='0\n'
            report['same_policy_hash']=all(r['policy_hash']==policy['sha256'] for r in report['runs'])
        finally: runner.stop()
    report['passed']=len(report['runs'])==3 and all(r['status']=='succeeded' and r['rule_observed'] for r in report['runs']) and report['content_valid'] and report['original_unchanged'] and report['same_policy_hash'] and 'write_file' in report['runs'][1]['tool_calls']
    output=Path(__file__).resolve().parents[1]/'.local/real-ollama-check.json';output.parent.mkdir(exist_ok=True);output.write_text(json.dumps(report,indent=2))
    print(json.dumps({'passed':report['passed'],'report':str(output)}),flush=True)
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())

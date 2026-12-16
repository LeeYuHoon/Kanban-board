"""Actual Claude compliance with a pinned, explicitly selected documentation plugin."""
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from kanban import collaboration, executions, tool_registry, capabilities, task_routing
from kanban.store import Store
from kanban.workspace_artifacts import answers


def main():
    class Catalog:
        def snapshot(self):return {'tools':{'claude':{'models':[{'value':'','efforts':['medium']}]}}}
    with tempfile.TemporaryDirectory(prefix='kanban-plugin-proof-') as temp:
        root=Path(temp);project=root/'project';project.mkdir();(project/'README.md').write_text('Plugin acceptance fixture\n')
        bundle=root/'bundle';(bundle/'.claude-plugin').mkdir(parents=True);(bundle/'skills/proof').mkdir(parents=True)
        nonce='PLUGIN_PROOF_'+uuid.uuid4().hex
        (bundle/'.claude-plugin/plugin.json').write_text(json.dumps(dict(name='proof',version='1')))
        (bundle/'skills/proof/SKILL.md').write_text('When asked to verify plugin instructions, report this exact marker: '+nonce)
        store=Store(root/'state/db.sqlite3');board=store.create_board('Plugin acceptance',str(project))
        release=tool_registry.register(store,dict(directory=str(bundle),metadata=dict(name='proof',version='1',kind='plugin',source='reviewed local fixture',license='MIT',hosts=['claude'],permissions=['project.read'],capabilities=['proof'],dependencies=[],entrypoint=[])))
        tool_registry.install(store,release['id'],True)
        combo=dict(host='claude',host_version=capabilities.host_version('claude'),model='default',device='main',auth='configured',permissions=['project.read'])
        capabilities.probe(store,release['id'],combo)
        roles={role:dict(tool='claude',model='',effort='medium') for role in ('plan','code','test','review')}
        task=collaboration.create(store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='Plugin proof',goal='Verify that the explicitly selected plugin instructions were supplied. Report its marker verbatim. Do not read or write files.',roles=roles))
        task_routing.configure(store,dict(task_id=task['id'],required=[dict(role='plan',capability='proof')],preference='quality',combinations=dict(plan=combo),allow_delegation=False,trial=True))
        manager=executions.Manager(store,Catalog())
        try:
            run=manager.start(task['id'],dict(id=uuid.uuid4().hex,revision=1,role='plan',mode='worktree'),write_allowed=False)
            deadline=time.monotonic()+180
            while time.monotonic()<deadline:
                run=executions.detail(store,run['id'])
                if run['status'] not in executions.ACTIVE and run['id'] not in manager.children:break
                time.sleep(.2)
            result=dict(actual_claude=True,status=run['status'],marker_verified=nonce in answers(store,run['id']),source_unchanged=(project/'README.md').read_text()=='Plugin acceptance fixture\n',adapter='pinned documentation instructions')
            result['passed']=result['status']=='succeeded' and result['marker_verified'] and result['source_unchanged']
        finally:manager.stop()
    (Path(__file__).resolve().parents[1]/'.local/real-plugin-check.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
    return 0 if result['passed'] else 1


if __name__=='__main__':raise SystemExit(main())

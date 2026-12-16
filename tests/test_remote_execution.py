import copy
import json
import os
from pathlib import Path
import sys
import time
import unittest
import uuid
from unittest.mock import patch

import tests.test_remote_transport as fixture
from tests.test_executions import FAKE
from tests.test_workflows import FLOW_FAKE
from kanban import collaboration as c, executions as r, workflows, model_catalog as m
from kanban.remote_execution import Service,Gateway
from kanban.remote import RemoteRejected

class Models:
    def get(self):return self.snapshot()
    def snapshot(self):return {'tools':{k:{'models':[{'value':'qa','efforts':['medium']}]} for k in ('claude','codex')}}
    def start(self):pass
    def stop(self):pass

class RemoteExecutionTests(unittest.TestCase):
    def setUp(self):
        fixture.TransportTests.setUp(self)
        self.bin=self.root/'bin';self.bin.mkdir()
        for name in ('claude','codex'):
            file=self.bin/name;file.write_text('#!'+sys.executable+'\n'+FAKE);file.chmod(0o700)
        env=patch.dict(os.environ,{'PATH':str(self.bin)+os.pathsep+os.environ['PATH']});env.start();self.addCleanup(env.stop)
        self.project=self.root/'remote project';self.project.mkdir()
        for args in (('init',),('config','user.name','QA'),('config','user.email','qa@example.invalid')):r.git(self.project,*args)
        (self.project/'input.txt').write_text('original');r.git(self.project,'add','.');r.git(self.project,'commit','-m','fixture')
        self.board=self.source.create_board('Remote QA',str(self.project))
        self.service=Service(self.source,self.device);self.service.models=Models();self.service.runner.catalog=self.service.models
        self.service.start();self.addCleanup(self.service.stop)
        self.manager.connect('home',self.device['id'])
        self.gateway=Gateway(self.main,self.manager)

    def task(self,goal='hello'):
        self.gateway.authorize(self.device['id'])
        board=self.gateway.refresh_projects(self.device['id'])['projects'][0]
        roles={k:dict(tool='codex',model='qa',effort='medium') for k in c.ROLES}
        return c.create(self.main,dict(id=uuid.uuid4().hex,board_id=board['id'],title='Remote task',goal=goal,roles=roles))

    def wait(self,run):
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            self.gateway.poll(run['id']);value=r.detail(self.main,run['id'])
            if value['status'] not in r.ACTIVE:return value
            time.sleep(.05)
        self.fail('remote timeout '+repr(value))

    def test_pasted_images_go_to_the_remote_computer_once(self):
        import base64
        from kanban import attachments
        image=b'\x89PNG\r\n\x1a\n'+b'x'*400000   # larger than an ordinary request may be
        name=attachments.save(self.main,dict(data=base64.b64encode(image).decode()))['name']
        task=self.task('hello [이미지 '+name+']')
        ops,real=[],self.manager.transport.rpc   # both test databases share one folder, so count what is sent
        self.manager.transport.rpc=lambda machine,request:(ops.append(request['op']),real(machine,request))[1]
        for number in range(2):
            run=self.gateway.start(task['id'],dict(id=uuid.uuid4().hex,role='plan',revision=1,mode='read-only',instruction='[이미지 '+name+']'))
            self.assertEqual(self.wait(run)['status'],'succeeded')
        self.assertEqual(attachments.load(self.source,name),(image,'image/png'))
        self.assertEqual(ops.count('execution-image'),1)
        self.assertLess(ops.index('execution-image'),ops.index('execution-start'))
        with self.assertRaisesRegex(ValueError,'너무 큽니다'):self.gateway._call(self.device['id'],'execution-models',padding='x'*300000)

    def test_remote_rules_are_non_destructive_and_pinned(self):
        (self.project/'AGENTS.md').write_text('REMOTE_COMMON_RULE_V1')
        task=self.task()
        draft=self.gateway.policy_preview(task['board_id'])
        self.assertEqual(draft['device_id'],self.device['id'])
        approved=self.gateway._call(self.device['id'],'execution-policy-approve',data=dict(draft_id=draft['id'],body=draft['body'],acknowledged=True))
        self.assertEqual((self.project/'AGENTS.md').read_text(),'REMOTE_COMMON_RULE_V1')
        run=self.gateway.start(task['id'],dict(id=uuid.uuid4().hex,role='plan',revision=1,mode='read-only'))
        done=self.wait(run);self.assertEqual(done['status'],'succeeded')
        self.assertEqual(json.loads(done['policy_snapshot'])['sha256'],approved['sha256'])
        (self.project/'AGENTS.md').write_text('REMOTE_COMMON_RULE_V2')
        draft=self.gateway.policy_preview(task['board_id'])
        self.gateway._call(self.device['id'],'execution-policy-approve',data=dict(draft_id=draft['id'],body=draft['body'],acknowledged=True))
        pinned=self.gateway._call(self.device['id'],'execution-task-policy',task_id=task['id'])['policy']
        self.assertEqual(pinned['sha256'],approved['sha256'])
        self.assertEqual(self.gateway.policy_current(task['board_id'])['policy']['version'],2)

    def test_log_token_does_not_authorize_execution(self):
        device=self.manager._device(self.device['id'])
        with self.assertRaises(RemoteRejected):
            self.transport.rpc('home',dict(self.manager._request(device,'execution-projects'),execution_token=''))
        self.assertFalse(self.service.runner.children)

    def test_lost_start_reply_and_output_resume_without_duplicate(self):
        task=self.task('EDIT');data=dict(id=uuid.uuid4().hex,role='code',revision=1,mode='worktree')
        real=self.transport.rpc
        def lost(machine,request):
            result=real(machine,request)
            if request['op']=='execution-start':raise OSError('simulated lost response')
            return result
        with patch.object(self.transport,'rpc',side_effect=lost):run=self.gateway.start(task['id'],data)
        done=self.wait(run);self.assertEqual(done['status'],'succeeded',done)
        self.assertEqual(len(r.listing(self.source,task['id'])),1)
        before=r.output(self.main,run['id']);self.gateway.poll(run['id']);after=r.output(self.main,run['id']);self.assertEqual(before['events'],after['events'])
        self.assertTrue((Path(done['workspace'])/'result.txt').exists());self.assertFalse((self.project/'result.txt').exists())
        self.assertEqual(self.gateway.start(task['id'],data)['id'],run['id'])

    def test_cancel_before_start_and_revoke_stops_running(self):
        task=self.task('WAIT');identifier=uuid.uuid4().hex
        self.gateway._call(self.device['id'],'execution-stop',id=identifier)
        run=self.gateway.start(task['id'],dict(id=identifier,role='plan',revision=1,mode='read-only'))
        self.assertEqual(run['status'],'failed');self.assertFalse(self.service.runner.children)
        run=self.gateway.start(task['id'],dict(id=uuid.uuid4().hex,role='plan',revision=1,mode='read-only'))
        self.gateway.revoke(self.device['id'])
        deadline=time.monotonic()+8
        while self.service.runner.children and time.monotonic()<deadline:time.sleep(.05)
        self.assertFalse(self.service.runner.children)
        self.assertEqual(r.detail(self.source,run['id'])['status'],'stopped')

    def test_remote_automatic_workflow_cache_and_apply(self):
        for name in ('claude','codex'):(self.bin/name).write_text('#!'+sys.executable+'\n'+FLOW_FAKE)
        (self.project/'app.py').write_text('ANSWER=0\n')
        (self.project/'test_app.py').write_text('import unittest\nfrom app import ANSWER\nclass Test(unittest.TestCase):\n def test_answer(self):self.assertEqual(ANSWER,42)\n')
        r.git(self.project,'add','.');r.git(self.project,'commit','-m','test')
        from kanban import browser_check
        browser={'browser':dict(paths=[],command=None)} if browser_check.chrome() else {}
        task=self.task();data=dict(id=uuid.uuid4().hex,revision=1,validation=['python3','-m','unittest','test_app'],max_retries=0,max_seconds=120,max_runs=8,**browser)
        with self.assertRaises(ValueError):self.gateway.create_flow(task['id'],dict(data,browser=dict(paths=['x'],command=None)))
        state=self.gateway.create_flow(task['id'],data)
        self.assertEqual(state['max_seconds'],120);self.assertEqual(state['max_runs'],8)
        deadline=time.monotonic()+25
        while time.monotonic()<deadline:
            state=self.gateway.poll_flow(state['id'])
            if state['status']=='awaiting_plan':
                state=self.gateway.flow_action(state['id'],'plan',data={'revision':state['plan_revision'],'text':state['plan'],'approve':True})
            if state['status'] not in workflows.ACTIVE:break
            time.sleep(.1)
        self.assertEqual(state['status'],'awaiting_approval',state)
        self.assertEqual(len(r.listing(self.main,task['id'])),6 if browser else 5)
        if browser:self.assertIn('건너뛰었습니다',state['browser']['skipped'],'the remote computer ran the check and Main received the report')
        with self.assertRaises(ValueError) as refused:self.gateway.flow_action(state['id'],'confirm',data={'pending':'0'*32,'items':[]})
        self.assertIn('직접 확인을 기다리는 단계가 아닙니다',str(refused.exception),'the request reaches the remote engine')
        evidence=self.gateway.flow_action(state['id'],'diff')
        state=self.gateway.flow_action(state['id'],'apply',data={'digest':evidence['digest']})
        self.assertEqual(state['status'],'applied');self.assertEqual((self.project/'app.py').read_text(),'ANSWER=42\n')

if __name__=='__main__':unittest.main()

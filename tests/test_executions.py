import copy
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from kanban import collaboration as c, executions as r
from kanban.execution_auth import Access
from kanban.execution_worker import command
from kanban.server import handler
from kanban.store import Store

FAKE = r'''
import json, os, pathlib, signal, subprocess, sys, time
prompt=sys.stdin.read()
pathlib.Path('invocation.json').write_text(json.dumps(sys.argv)) if 'worktree' in prompt else None
if 'WAIT' in prompt:
    child=subprocess.Popen([sys.executable,'-c','import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(90)'])
    print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'CHILD:'+str(child.pid)}}),flush=True)
    time.sleep(90)
if 'EDIT' in prompt: pathlib.Path('result.txt').write_text('isolated edit')
if pathlib.Path(sys.argv[0]).name == 'claude':
    print(json.dumps({'type':'assistant','session_id':'qa-session','message':{'content':[{'type':'text','text':'한글 <img src=x onerror=alert(1)>'}]}}),flush=True)
    if 'INCOMPLETE' not in prompt: print(json.dumps({'type':'result','subtype':'success','is_error':False,'session_id':'qa-session','result':'done'}),flush=True)
else:
    print(json.dumps({'type':'thread.started','thread_id':'qa-thread'}),flush=True)
    print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'한글 <img src=x onerror=alert(1)>'}}),flush=True)
    if 'INCOMPLETE' not in prompt: print(json.dumps({'type':'turn.completed','usage':{}}),flush=True)
'''

class Catalog:
    def snapshot(self):
        return {'tools':{k:{'models':[{'value':'qa','efforts':['medium']}]} for k in ('claude','codex')}}

class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.project=self.root/'project';self.project.mkdir()
        self.bin=self.root/'bin';self.bin.mkdir()
        for name in ('claude','codex'):
            path=self.bin/name;path.write_text('#!'+sys.executable+'\n'+FAKE);path.chmod(0o700)
        env=patch.dict(os.environ,{'PATH':str(self.bin)+os.pathsep+os.environ['PATH']})
        env.start();self.addCleanup(env.stop)
        for args in (('init',),('config','user.name','QA'),('config','user.email','qa@example.invalid')):
            r.git(self.project,*args)
        (self.project/'input.txt').write_text('original')
        r.git(self.project,'add','.');r.git(self.project,'commit','-m','fixture')
        self.store=Store(self.root/'state'/'test.sqlite3')
        self.board=self.store.create_board('QA',str(self.project))
        self.manager=r.Manager(self.store,Catalog());self.addCleanup(self.manager.stop)

    def task(self,goal='Hello',tool='codex'):
        roles=copy.deepcopy(c.DEFAULT_ROLES)
        roles['plan']={'tool':tool,'model':'qa','effort':'medium'}
        return c.create(self.store,dict(id=uuid.uuid4().hex,board_id=self.board['id'],title='QA',goal=goal,roles=roles))

    def start(self,task,mode='read-only'):
        data=dict(id=uuid.uuid4().hex,role='plan',revision=task['revision'],mode=mode)
        return self.manager.start(task['id'],data),data

    def wait(self,run):
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            value=r.detail(self.store,run['id'])
            if value['status'] not in r.ACTIVE:
                # Wait for supervisor/group cleanup to release slot too.
                while self.manager.children and time.monotonic()<deadline: time.sleep(.02)
                return value
            time.sleep(.02)
        self.fail('worker timeout: '+repr(value))

    def test_both_tools_success_persistence_and_structured_completion(self):
        for tool in ('claude','codex'):
            task=self.task(tool=tool);run,data=self.start(task);done=self.wait(run)
            self.assertEqual(done['status'],'succeeded',done)
            self.assertEqual(done['model'],'qa');self.assertEqual(done['effort'],'medium')
            self.assertTrue(done['session_id'])
            self.assertEqual(self.manager.start(task['id'],data)['id'],run['id'])
            with self.assertRaises(c.Conflict): self.manager.start(task['id'],dict(data,mode='worktree'))
            raw=r.output(Store(self.store.path),run['id'])
            self.assertIn('onerror', ''.join(e['text'] for e in raw['events']))
            self.assertEqual(r.output(self.store,run['id'],raw['cursor'])['events'],[])
        incomplete,_=self.start(self.task('INCOMPLETE'))
        self.assertEqual(self.wait(incomplete)['status'],'failed')
        self.assertEqual((self.project/'input.txt').read_text(),'original')

    def test_worktree_isolation_dirty_guard_and_snapshot(self):
        task=self.task('EDIT');run,_=self.start(task,'worktree');done=self.wait(run)
        self.assertEqual(done['status'],'succeeded',done)
        self.assertEqual((Path(done['workspace'])/'result.txt').read_text(),'isolated edit')
        self.assertFalse((self.project/'result.txt').exists())
        self.assertEqual(done['base_commit'],r.git(self.project,'rev-parse','HEAD'))
        c.update(self.store,task['id'],dict(revision=1,title='new',goal='different',roles=task['roles']))
        self.assertEqual(r.detail(self.store,run['id'])['goal'],'EDIT')
        for folder in ('research-reports','task-reports'): # the app's own reports never block a run
            (self.project/folder).mkdir();(self.project/folder/'report.md').write_text('report')
        run,_=self.start(self.task('EDIT'),'worktree')
        self.assertEqual(self.wait(run)['status'],'succeeded')
        (self.project/'dirty.txt').write_text('keep')
        run,_=self.start(self.task(),'worktree')
        self.assertEqual(self.wait(run)['status'],'failed')
        self.assertIn('Git 변경',r.detail(self.store,run['id'])['error'])

    def test_new_project_auto_git_readonly_and_preparation_failure_retry(self):
        project = self.root / 'new-project'; project.mkdir()
        (project / 'app.py').write_text('original')
        self.board = self.store.create_board('New', str(project))
        readonly, _ = self.start(self.task())
        self.assertEqual(self.wait(readonly)['status'], 'succeeded')
        self.assertFalse((project / '.git').exists())
        task = self.task('EDIT')
        # Reproduce a persisted preparation failure from the previous version.
        with patch.object(subprocess, 'Popen', side_effect=OSError('fixture')):
            with self.assertRaises(OSError):
                failed, data = self.start(task, 'worktree')
        with self.store.connect() as db:
            previous = db.execute('SELECT id FROM workspace_runs WHERE task_id=?', (task['id'],)).fetchone()['id']
        run = self.manager.start(task['id'], dict(id=uuid.uuid4().hex, role='plan', revision=1,
                                               mode='worktree', parent=previous))
        done = self.wait(run)
        self.assertEqual(done['status'], 'succeeded', done)
        self.assertEqual(done['workspace_key'], run['id'])
        self.assertEqual((project / 'app.py').read_text(), 'original')
        self.assertFalse((project / 'result.txt').exists())
        self.assertEqual((Path(done['workspace']) / 'result.txt').read_text(), 'isolated edit')
        self.assertEqual(r.git(project, 'status', '--porcelain'), '')
        continued = self.manager.start(task['id'], dict(id=uuid.uuid4().hex, role='plan', revision=1,
                                                     mode='worktree', parent=done['id']))
        self.assertEqual(self.wait(continued)['workspace'], done['workspace'])

    def test_stop_kills_descendants_blocks_overlap_and_task_edit(self):
        task=self.task('WAIT');run,_=self.start(task)
        deadline=time.monotonic()+8;child=None
        while time.monotonic()<deadline:
            events=r.output(self.store,run['id'])['events']
            for e in events:
                if 'CHILD:' in e['text']:child=int(json.loads(e['text'])['item']['text'].split(':')[1])
            if child:break
            time.sleep(.03)
        self.assertIsNotNone(child)
        with self.assertRaises(c.Conflict):self.start(self.task())
        with self.assertRaises(c.Conflict):c.update(self.store,task['id'],dict(revision=1,archived=True))
        self.manager.stop_run(run['id']);done=self.wait(run)
        self.assertEqual(done['status'],'stopped',done)
        # macOS init may briefly retain a zombie; it cannot execute or hold the slot.
        check=subprocess.run(['ps','-o','stat=','-p',str(child)],capture_output=True,text=True)
        self.assertTrue(not check.stdout.strip() or check.stdout.strip().startswith('Z'),check.stdout)
        next_run,_=self.start(self.task());self.assertEqual(self.wait(next_run)['status'],'succeeded')

    def test_lifeline_and_recovery_never_resubmit(self):
        run,_=self.start(self.task('WAIT'))
        self.manager.stop() # same stdin EOF that an abruptly exited server produces
        done=self.wait(run);self.assertEqual(done['status'],'stopped',done)
        with self.store.connect() as db:db.execute("UPDATE workspace_runs SET status='running' WHERE id=?",(run['id'],))
        new=r.Manager(Store(self.store.path),Catalog());self.addCleanup(new.stop)
        self.assertEqual(r.detail(self.store,run['id'])['status'],'interrupted')
        self.assertEqual(new.children,{})

    def test_stop_when_cli_never_reads_long_prompt(self):
        (self.bin/'codex').write_text('#!'+sys.executable+'\nimport time\ntime.sleep(90)\n')
        run,_=self.start(self.task('가'*9900))
        time.sleep(.3)
        started=time.monotonic()
        self.manager.stop_run(run['id'])
        self.assertEqual(self.wait(run)['status'],'stopped')
        self.assertLess(time.monotonic()-started,7)

    def test_abrupt_server_death_closes_worker_lifeline(self):
        task=self.task('WAIT')
        code='''
import json,sys,time,uuid
from kanban.executions import Manager
from kanban.store import Store
from tests.test_executions import Catalog
manager=Manager(Store(sys.argv[1]),Catalog())
run=manager.start(sys.argv[2],dict(id=uuid.uuid4().hex,role='plan',revision=1,mode='read-only'))
print(json.dumps(run),flush=True)
time.sleep(90)
'''
        parent=subprocess.Popen([sys.executable,'-u','-c',code,str(self.store.path),task['id']],
                                stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        try:
            run=json.loads(parent.stdout.readline())
            deadline=time.monotonic()+8
            while not r.output(self.store,run['id'])['events'] and time.monotonic()<deadline:time.sleep(.03)
            self.assertTrue(r.output(self.store,run['id'])['events'])
            parent.kill();parent.wait(timeout=2)
            self.assertEqual(self.wait(run)['status'],'stopped')
        finally:
            if parent.poll() is None:parent.kill();parent.wait()
            parent.stdout.close();parent.stderr.close()

    def test_output_chunks_are_lossless_and_validation(self):
        run,_=self.start(self.task());self.wait(run)
        text='한글\n'*600000
        r.append(self.store,run['id'],'system',text)
        cursor=0;collected=''
        while True:
            batch=r.output(self.store,run['id'],cursor);cursor=batch['cursor']
            collected+=''.join(x['text'] for x in batch['events'] if x['channel']=='system')
            if not batch['more']:break
        self.assertEqual(collected,text)
        with self.assertRaises(ValueError):r.output(self.store,run['id'],-1)
        task=self.task();self.project.rename(self.root/'moved')
        with self.assertRaisesRegex(ValueError,'폴더가 없습니다'):self.start(task)

    def test_command_permissions_and_local_config_fail_closed(self):
        for tool in ('claude','codex'):
            args=command(dict(tool=tool,mode='read-only',effort='medium',model='qa'))
            self.assertFalse(any('bypass' in a or 'dangerously' in a for a in args))
            self.assertIn('read-only' if tool=='codex' else 'Read,Glob,Grep',args)
        config=self.project/'.codex';config.mkdir();(config/'config.toml').write_text('')
        run,_=self.start(self.task());done=self.wait(run)
        self.assertEqual(done['status'],'failed');self.assertIn('Codex 실행 설정',done['error'])

    def test_http_capability_and_cross_site_guards(self):
        access=Access(self.root/'capability.json',0)
        self.assertEqual((self.root/'capability.json').stat().st_mode&0o777,0o600)
        server=ThreadingHTTPServer(('127.0.0.1',0),handler(self.store,runner=self.manager,access=access))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        def req(path,data,headers=None):
            conn=HTTPConnection('127.0.0.1',server.server_address[1]);conn.request('POST',path,json.dumps(data),{'Content-Type':'application/json',**(headers or {})})
            response=conn.getresponse();result=response.status,json.loads(response.read()),response.getheader('Set-Cookie');conn.close();return result
        task=self.task();path='/api/execution/start/'+task['id'];data=dict(id=uuid.uuid4().hex,role='plan',revision=1,mode='read-only')
        self.assertEqual(req(path,data)[0],403)
        self.assertEqual(req('/api/execution/access',{'token':'wrong'})[0],403)
        status,_,cookie=req('/api/execution/access',{'token':access.token});self.assertEqual(status,200)
        self.assertIn('HttpOnly',cookie);self.assertIn('SameSite=Strict',cookie)
        for headers in ({'Origin':'http://evil.example'},{'Host':'evil.example'},{'Sec-Fetch-Site':'cross-site'}):
            self.assertEqual(req(path,data,{'Cookie':cookie,**headers})[0],403)
        status,run,_=req(path,data,{'Cookie':cookie});self.assertEqual(status,200)
        self.assertEqual(self.wait(run)['status'],'succeeded')
        self.assertFalse(Access().allowed(cookie)) # a server with no state file shares nothing
        restarted=Access(self.root/'capability.json',0) # the same launcher state after a restart
        self.assertTrue(restarted.allowed(cookie));self.assertNotEqual(restarted.token,access.token)
        kept=self.root/'capability-session.json';self.assertEqual(kept.stat().st_mode&0o777,0o600)
        self.assertNotIn(access.session,(self.root/'capability.json').read_text())
        kept.chmod(0o644);self.assertFalse(Access(self.root/'capability.json',0).allowed(cookie)) # readable by others: replaced
        self.assertEqual(kept.stat().st_mode&0o777,0o600)
        kept.unlink();self.assertFalse(Access(self.root/'capability.json',0).allowed(cookie)) # deleting the file revokes

if __name__=='__main__':unittest.main()

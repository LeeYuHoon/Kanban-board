import copy
import json
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch
from kanban import policies as p, policy_import as imp, collaboration as c, executions as r
from kanban.store import Store

class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'project';self.root.mkdir()
        self.store=Store(Path(self.temp.name)/'state/db.sqlite3')
        self.board=self.store.create_board('Rules',str(self.root))['id']
        (self.root/'AGENTS.md').write_text('한국어 응답. 모든 변경에 테스트.\n[도메인](docs/domain.md)\n')
        (self.root/'docs').mkdir();(self.root/'docs/domain.md').write_text('가격은 정수입니다.\n')
    def approve(self):
        draft=p.preview(self.store,self.board)
        return p.approve(self.store,dict(draft_id=draft['id'],body=draft['body'],acknowledged=True))
    def test_non_destructive_discovery_and_version(self):
        before=(self.root/'AGENTS.md').read_bytes();doc=self.approve()
        self.assertEqual(doc['sha256'],imp.digest(doc['body']))
        self.assertEqual((self.root/'AGENTS.md').read_bytes(),before)
        self.assertEqual([s['path'] for s in doc['sources']],['AGENTS.md','docs/domain.md'])
        self.assertEqual(p.current(self.store,self.board),doc)
    def test_missing_cycle_external_secret_and_symlink(self):
        (self.root/'AGENTS.md').write_text('[missing](missing.md) [cycle](docs/domain.md) [secret](.env.md) [outside](../outside.md) [link](linked.md)')
        (self.root/'docs/domain.md').write_text('[back](../AGENTS.md)')
        (self.root/'.env.md').write_text('DO_NOT_COLLECT')
        (self.root.parent/'outside.md').write_text('OUTSIDE')
        (self.root/'linked.md').symlink_to(self.root/'.env.md')
        draft=p.preview(self.store,self.board);kinds={i['kind'] for i in draft['issues']}
        self.assertTrue({'missing','cycle','excluded','outside'}<=kinds)
        self.assertNotIn('DO_NOT_COLLECT',draft['body']);self.assertNotIn('OUTSIDE',draft['body'])
        with self.assertRaises(ValueError):p.approve(self.store,dict(draft_id=draft['id'],body=draft['body'],acknowledged=True))
    def test_conflict_duplicate_and_personal_notice(self):
        (self.root/'CLAUDE.md').write_text('작은 변경의 테스트 생략 가능')
        (self.root/'.codex').mkdir();(self.root/'.codex/AGENTS.md').write_text((self.root/'AGENTS.md').read_text())
        personal=self.root.parent/'home';(personal/'.claude').mkdir(parents=True);(personal/'.claude/CLAUDE.md').write_text('PERSONAL_SECRET')
        with patch('kanban.policies.Path.home',return_value=personal):draft=p.preview(self.store,self.board)
        self.assertTrue({'conflict','duplicate','personal'} <= {i['kind'] for i in draft['issues']})
        self.assertNotIn('PERSONAL_SECRET',json.dumps(draft))
    def test_stale_draft_rejected(self):
        draft=p.preview(self.store,self.board);(self.root/'docs/domain.md').write_text('changed')
        with self.assertRaises(c.Conflict):p.approve(self.store,dict(draft_id=draft['id'],body=draft['body'],acknowledged=True))
    def test_concurrent_approval_and_pinned_version(self):
        old=self.approve()
        with self.store.connect() as db:p.pin(db,'task',self.board)
        draft=p.preview(self.store,self.board);new=self.approve()
        self.assertEqual(new['version'],2)
        with self.assertRaises(c.Conflict):p.approve(self.store,dict(draft_id=draft['id'],body=draft['body'],acknowledged=True))
        with self.store.connect() as db:self.assertEqual(p.pin(db,'task',self.board),old)
        self.assertEqual(p.snapshot(self.store,'task'),old)
    def test_empty_rules_pin_is_also_immutable(self):
        with self.store.connect() as db:old=p.pin(db,'task',self.board)
        self.approve()
        with self.store.connect() as db:self.assertEqual(p.pin(db,'task',self.board),old)
    def test_unapproved_draft_blocks_new_run(self):
        p.preview(self.store,self.board)
        with self.store.connect() as db, self.assertRaises(ValueError):p.pin(db,'task',self.board)
    def test_digest_tamper_rejected(self):
        doc=self.approve();doc['body']='changed'
        with self.assertRaises(ValueError):p.prompt(doc)
    def test_import_limits(self):
        (self.root/'AGENTS.md').write_text('a'*(imp.MAX_BYTES+1))
        self.assertIn('limit',{i['kind'] for i in imp.discover(self.root)['issues']})
    def test_encoded_local_reference_and_external_schemes(self):
        (self.root/'docs'/'rule with space.md').write_text('ENCODED_RULE')
        (self.root/'AGENTS.md').write_text('[rules](docs/rule%20with%20space.md?view=1#section) [web](https://example.com/a.md) [network](//example.com/a.md)')
        result=imp.discover(self.root)
        self.assertIn('ENCODED_RULE',result['body'])
        self.assertEqual(result['issues'],[])
        self.assertEqual(len(result['edges']),1)
    def test_non_regular_rule_file_is_blocked(self):
        import os
        (self.root/'AGENTS.md').unlink()
        os.mkfifo(self.root/'AGENTS.md')
        result=imp.discover(self.root)
        self.assertEqual(result['sources'],[])
        self.assertIn('encoding',{i['kind'] for i in result['issues']})
    def test_directory_rule_is_blocked(self):
        (self.root/'AGENTS.md').unlink()
        (self.root/'AGENTS.md').mkdir()
        self.assertIn('encoding',{i['kind'] for i in imp.discover(self.root)['issues']})

class PolicyExecutionTests(unittest.TestCase):
    from tests.test_executions import ExecutionTests as Fixture
    setUp=Fixture.setUp
    task=Fixture.task
    start=Fixture.start
    wait=Fixture.wait
    def test_worker_uses_approved_snapshot_across_handoff(self):
        (self.project/'AGENTS.md').write_text('COMMON_POLICY_MARKER')
        draft=p.preview(self.store,self.board['id']);first=p.approve(self.store,dict(draft_id=draft['id'],body=draft['body'],acknowledged=True))
        # Fake CLI verifies actual stdin passed through supervisor, not just helper output.
        for tool in ('codex','claude'):
            executable=self.bin/tool
            executable.write_text('#!'+__import__('sys').executable+'\nimport sys,json\ns=sys.stdin.read()\nassert "COMMON_POLICY_MARKER" in s\nassert "NEW_POLICY_MARKER" not in s\nprint(json.dumps({"type":"result","subtype":"success","result":"done"} if "--print" in sys.argv else {"type":"turn.completed"}))\n');executable.chmod(0o700)
        task=self.task();run,_=self.start(task);self.assertEqual(self.wait(run)['status'],'succeeded')
        (self.project/'AGENTS.md').write_text('NEW_POLICY_MARKER')
        draft=p.preview(self.store,self.board['id']);p.approve(self.store,dict(draft_id=draft['id'],body=draft['body'],acknowledged=True))
        follow=self.manager.start(task['id'],dict(id=uuid.uuid4().hex,role='plan',revision=task['revision'],mode='read-only',parent=run['id'],assignment=dict(tool='claude',model='qa',effort='medium')))
        self.assertEqual(self.wait(follow)['status'],'succeeded')
        self.assertEqual(json.loads(r.detail(self.store,follow['id'])['policy_snapshot'])['sha256'],first['sha256'])

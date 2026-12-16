import time
import unittest
import uuid
from kanban import collaboration as c
from tests import test_executions as fixture

class TerminalTests(unittest.TestCase):
    setUp=fixture.ExecutionTests.setUp
    task=fixture.ExecutionTests.task
    start=fixture.ExecutionTests.start
    wait=fixture.ExecutionTests.wait
    def test_reattach_lease_and_automation_exclusion(self):
        task=self.task();owner=uuid.uuid4().hex;terminal=self.manager.terminals.start(task['id'],owner)
        with self.assertRaises(c.Conflict):self.start(task)
        with self.assertRaises(c.Conflict):self.manager.terminals.input(terminal['id'],uuid.uuid4().hex,'echo should-not-run\n')
        self.manager.terminals.input(terminal['id'],owner,"printf 'TERMINAL_MARKER\\n'\n")
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            output=self.manager.terminals.output(terminal['id'])
            if any('TERMINAL_MARKER' in event['text'] for event in output['events']):break
            time.sleep(.05)
        else:self.fail('No terminal output')
        self.assertEqual(self.manager.terminals.start(task['id'],owner)['id'],terminal['id'])
        self.assertNotIn('owner',output)
        with self.store.connect() as db:db.execute('UPDATE workspace_terminals SET lease_until=0 WHERE id=?',(terminal['id'],))
        new_owner=uuid.uuid4().hex;self.manager.terminals.claim(terminal['id'],new_owner)
        with self.assertRaises(c.Conflict):self.manager.terminals.input(terminal['id'],owner,'')
        self.manager.terminals.close(terminal['id'],new_owner)
        for _ in range(100):
            if self.manager.terminals.output(terminal['id'])['status']=='closed':break
            time.sleep(.05)
        self.assertEqual(self.manager.terminals.output(terminal['id'])['status'],'closed')
        run,_=self.start(task);self.assertEqual(self.wait(run)['status'],'succeeded')
    def test_shutdown_closes_shell(self):
        task=self.task();terminal=self.manager.terminals.start(task['id'],uuid.uuid4().hex)
        self.manager.terminals.stop();self.assertEqual(self.manager.terminals.output(terminal['id'])['status'],'closed')

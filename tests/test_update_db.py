import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from kanban.update_db import backup, inspect, prune, verify_and_protect


class UpdateBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'data.sqlite3'
        with sqlite3.connect(self.source) as db:
            db.execute('CREATE TABLE cards (id INTEGER PRIMARY KEY)')
            db.execute('INSERT INTO cards VALUES (1)')

    def test_schema_backup_is_protected_and_manual_backup_is_untouched(self):
        directory = self.root / 'backups'
        directory.mkdir()
        original = directory / 'pre-update-20260101-000000.sqlite3.ABC123'
        backup(self.source, original)
        with sqlite3.connect(self.source) as db:
            db.execute('ALTER TABLE cards ADD COLUMN note TEXT')
        protected = verify_and_protect(self.source, original)
        self.assertTrue(protected.name.startswith('pre-schema-'))
        self.assertEqual(inspect(protected)[0], 1)
        for number in range(2, 7):
            candidate = directory / f'pre-update-2026010{number}-000000.sqlite3.ABC123'
            candidate.write_bytes(b'older snapshot')
            os.utime(candidate, (number, number))
        os.utime(protected, (1, 1))
        manual = directory / 'kanban-manual.sqlite3'
        manual.write_bytes(b'manual')
        self.assertEqual(prune(directory), 2)
        self.assertTrue(protected.exists())
        self.assertTrue(manual.exists())
        self.assertEqual(len(list(directory.glob('pre-*.sqlite3.*'))), 4)

    def test_missing_source_cannot_leave_a_partial_backup(self):
        target = self.root / 'pre-update-20260101-000000.sqlite3.ABC123'
        target.touch()
        with self.assertRaises(sqlite3.Error):
            backup(self.root / 'missing.sqlite3', target)
        self.assertFalse(target.exists())

    def test_collaboration_loss_blocks_success_validation(self):
        from kanban.store import Store
        from kanban import collaboration
        store = Store(self.root / 'workspace.sqlite3')
        board = store.create_board('test', str(self.root))
        collaboration.create(store, dict(id='a'*32, board_id=board['id'], title='test', goal='goal',
                                         roles=collaboration.DEFAULT_ROLES))
        target = self.root / 'pre-update-20260101-000000.sqlite3.ABC123'
        backup(store.path, target)
        with store.connect() as db:
            db.execute('DELETE FROM collaboration_events')
            db.execute('DELETE FROM collaboration_tasks')
        with self.assertRaisesRegex(ValueError, '협업 데이터 수가 줄었습니다'):
            verify_and_protect(store.path, target)
        self.assertTrue(target.exists())

    def test_workflow_loss_blocks_update_even_when_cards_and_tasks_survive(self):
        from kanban.store import Store
        from kanban import collaboration
        store=Store(self.root/'workflow.sqlite3')
        board=store.create_board('QA',str(self.root))
        task=collaboration.create(store,dict(id='b'*32,board_id=board['id'],title='QA',goal='goal',roles=collaboration.DEFAULT_ROLES))
        with store.connect() as db:
            db.execute('INSERT INTO workspace_flows VALUES (?,?,?,?,?,?)',('c'*32,task['id'],'paused','{}','{}','2026-11-10'))
        target=self.root/'before.sqlite3';backup(store.path,target)
        with store.connect() as db:db.execute('DELETE FROM workspace_flows')
        with self.assertRaisesRegex(ValueError,'workspace_flows'):verify_and_protect(store.path,target)

    def test_card_loss_blocks_success_validation(self):
        target = self.root / 'pre-update-20260101-000000.sqlite3.ABC123'
        backup(self.source, target)
        with sqlite3.connect(self.source) as db:
            db.execute('DELETE FROM cards')
        with self.assertRaisesRegex(ValueError, '카드 수가 줄었습니다'):
            verify_and_protect(self.source, target)
        self.assertTrue(target.exists())


if __name__ == '__main__':
    unittest.main()

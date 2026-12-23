import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from kanban import daily_news_run as run


def sh(*args, cwd):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        sh('git', 'init', '-q', '--bare', '-b', 'main', 'origin.git', cwd=self.root)
        self.a = self.clone('a')
        (self.a / 'README.md').write_text('x')
        sh('git', 'add', '.', cwd=self.a)
        sh('git', 'commit', '-qm', 'start', cwd=self.a)
        sh('git', 'push', '-q', '-u', 'origin', 'main', cwd=self.a)
        self.b = self.clone('b')
        self.use(self.a)

    def clone(self, name):
        base = self.root / name
        base.mkdir()
        sh('git', 'clone', '-q', str(self.root / 'origin.git'), 'daily-news', cwd=base)
        folder = base / 'daily-news'
        sh('git', 'config', 'user.email', 't@example.com', cwd=folder)
        sh('git', 'config', 'user.name', 't', cwd=folder)
        return folder

    def use(self, folder):
        patcher = mock.patch.dict(os.environ, {'KANBAN_DB': str(folder.parent / 'kanban.sqlite3')})
        patcher.start()
        self.addCleanup(patcher.stop)

    def news(self, date, title='소식'):
        return {'date': date, 'generated_at': date + 'T08:31:00+09:00', 'summary': [],
                'sections': {'dev': [{'title': title, 'summary': '요약', 'source': 'https://example.com'}]}}

    def fake_collect(self, title='소식'):
        def collect(today, start):
            return self.news(today, title), {'sections': {'dev': [1]}}
        return mock.patch.object(run, 'collect', side_effect=collect)

    def weekday(self):
        return mock.patch.object(run, 'datetime', wraps=datetime, **{'now.return_value': datetime(2026, 12, 23, 8, 30, tzinfo=run.SEOUL)})

    def test_extract_takes_the_json_out_of_a_reply(self):
        self.assertEqual(run.extract('결과입니다\n```json\n{"a": {"b": 1}}\n```'), {'a': {'b': 1}})
        with self.assertRaises(ValueError):
            run.extract('없음')

    def test_since_starts_after_the_last_saved_day_and_caps_at_a_week(self):
        now = datetime(2026, 12, 23, 8, 30, tzinfo=run.SEOUL)
        self.assertEqual(run.since(now), now - timedelta(hours=24))
        (self.a / '2026-12-21.json').write_text(json.dumps(self.news('2026-12-21')))
        self.assertEqual(run.since(now), datetime(2026, 12, 21, 8, 31, tzinfo=run.SEOUL))
        self.assertEqual(run.since(now + timedelta(days=30)), now + timedelta(days=23))

    def test_run_collects_commits_and_pushes(self):
        with self.weekday(), self.fake_collect():
            self.assertEqual(run.run()['result'], 'succeeded')
        sh('git', 'pull', '-q', cwd=self.b)
        self.assertTrue((self.b / '2026-12-23.json').exists())
        self.assertEqual(json.loads((self.a.parent / 'daily-news-status.json').read_text())['result'], 'succeeded')

    def test_second_computer_skips_when_today_is_already_shared(self):
        with self.weekday(), self.fake_collect():
            run.run()
        self.use(self.b)
        with self.weekday(), self.fake_collect() as collect:
            self.assertEqual(run.run()['result'], 'skipped')
        collect.assert_not_called()
        self.assertTrue((self.b / '2026-12-23.json').exists())

    def test_race_keeps_the_first_upload(self):
        # B pulls before A pushes, then both collect the same day.
        self.use(self.b)
        with self.weekday():
            def collect(today, start):
                os.environ['KANBAN_DB'] = str(self.a.parent / 'kanban.sqlite3')
                with self.fake_collect('A 먼저'):
                    run.run()
                os.environ['KANBAN_DB'] = str(self.b.parent / 'kanban.sqlite3')
                return self.news(today, 'B 나중'), {'sections': {'dev': [1]}}
            with mock.patch.object(run, 'collect', side_effect=collect):
                result = run.run()
        self.assertIn('다른 컴퓨터', result['message'])
        self.assertIn('A 먼저', (self.b / '2026-12-23.json').read_text())

    def test_weekend_and_missing_archive(self):
        saturday = datetime(2026, 12, 26, 8, 30, tzinfo=run.SEOUL)
        with mock.patch.object(run, 'datetime', wraps=datetime, **{'now.return_value': saturday}):
            self.assertEqual(run.run()['result'], 'skipped')
        self.use(self.root / 'none' / 'daily-news')
        (self.root / 'none').mkdir()
        with self.weekday():
            self.assertEqual(run.run()['result'], 'failed')

    def test_failed_collection_is_recorded(self):
        with self.weekday(), mock.patch.object(run, 'collect', side_effect=RuntimeError('Claude Code 실행 실패: 로그인 필요')):
            result = run.run()
        self.assertEqual((result['result'], result['message']), ('failed', 'Claude Code 실행 실패: 로그인 필요'))
        self.assertFalse((self.a / '2026-12-23.json').exists())

    def test_load_before_the_scheduled_time_does_not_take_the_day(self):
        run.config_path().write_text(json.dumps({'mode': 'collect', 'at': '09:00'}))
        with self.weekday(), self.fake_collect() as collect:
            self.assertIn('예정 시각', run.run()['message'])
            collect.assert_not_called()
            self.assertEqual(run.run(force=True)['result'], 'succeeded')

    def test_login_failure_says_how_to_fix_it(self):
        reply = json.dumps({'is_error': True, 'result': 'Failed to authenticate: OAuth session expired'})
        with mock.patch.object(run.subprocess, 'run', return_value=mock.Mock(returncode=1, stdout=reply, stderr='')):
            with self.assertRaisesRegex(RuntimeError, 'OAuth session expired · 터미널에서 claude auth login'):
                run.collect('2026-12-23', datetime(2026, 12, 22, tzinfo=run.SEOUL))

    def test_schedule_carries_the_claude_profile(self):
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': '/profiles/me'}):
            self.assertEqual(run.plist_for('collect', (8, 30))['EnvironmentVariables']['CLAUDE_CONFIG_DIR'], '/profiles/me')

    def test_receive_pulls_without_running_claude(self):
        with self.weekday(), self.fake_collect():
            run.run()
        self.use(self.b)
        with mock.patch.object(run, 'collect') as collect:
            result = run.receive()
        collect.assert_not_called()
        self.assertEqual((result['result'], result['date']), ('received', '2026-12-23'))

    def test_schedule_per_mode(self):
        collect = run.plist_for('collect', (8, 30))
        self.assertEqual(collect['ProgramArguments'][-1], 'run')
        self.assertEqual([d['Weekday'] for d in collect['StartCalendarInterval']], [1, 2, 3, 4, 5])
        receive = run.plist_for('receive', None)
        self.assertEqual((receive['ProgramArguments'][-1], receive['StartInterval']), ('receive', 1800))
        self.assertNotIn('StartCalendarInterval', receive)
        for bad in ('8:3x', '24:00', '0830'):
            with self.assertRaises(ValueError):
                run.parse_time(bad)

    def test_install_question_defaults_to_off_and_hides_receive_on_remote(self):
        with mock.patch.object(run, 'install') as install:
            run.ask(answer=lambda prompt: '')
            install.assert_called_once_with('off', '08:30')
            install.reset_mock()
            answers = iter(['1', '09:00'])
            run.ask(answer=lambda prompt: next(answers))
            install.assert_called_once_with('collect', '09:00')
            with self.assertRaises(ValueError):
                run.ask(remote_only=True, answer=lambda prompt: '2')

    def test_off_and_install_write_the_mode_the_tab_shows(self):
        plist = self.root / 'agent.plist'
        with mock.patch.object(run, 'PLIST', plist), mock.patch.object(run.subprocess, 'run') as launchctl:
            run.install('receive')
            self.assertTrue(plist.exists())
            self.assertEqual(run.config()['mode'], 'receive')
            run.install('collect', '07:45')
            run.install('off')
            self.assertFalse(plist.exists())
            self.assertEqual((run.config()['mode'], run.config()['at']), ('off', '07:45'))   # 다시 켤 때 쓴다.
        self.assertTrue(all(call.args[0][0] == 'launchctl' for call in launchctl.call_args_list))

    def test_change_from_the_page_keeps_the_terminal_environment(self):
        plist = self.root / 'agent.plist'
        with mock.patch.object(run, 'PLIST', plist), mock.patch.object(run.subprocess, 'run'):
            with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': '/profiles/terminal'}):
                run.install('collect', '08:30')
            # 서버 프로세스에는 CLAUDE_CONFIG_DIR이 없다.
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop('CLAUDE_CONFIG_DIR', None)
                self.assertEqual(run.install('collect', '10:15', keep_env=True), {'mode': 'collect', 'time': '10:15'})
            import plistlib
            saved = plistlib.loads(plist.read_bytes())
        self.assertEqual(saved['EnvironmentVariables']['CLAUDE_CONFIG_DIR'], '/profiles/terminal')
        self.assertEqual({(d['Hour'], d['Minute']) for d in saved['StartCalendarInterval']}, {(10, 15)})
        with self.assertRaises(ValueError):
            run.install('collect', '25:00', keep_env=True)
        self.assertEqual(run.config()['at'], '10:15')   # 잘못된 시각은 아무것도 바꾸지 않는다.


    def test_checks_follow_the_mode(self):
        self.assertEqual(run.checks('off'), {})
        with mock.patch.object(run, '_check_claude', return_value={'ok': True}) as claude:
            self.assertEqual(set(run.checks('receive')), {'github'})
            claude.assert_not_called()
            self.assertEqual(set(run.checks('collect')), {'github', 'claude'})
        with self.assertRaises(ValueError):
            run.checks('rm')

    def test_github_check_uses_the_archive(self):
        self.assertTrue(run._check_github()['ok'])   # 받아 둔 보관 저장소의 origin에 닿는다.
        sh('git', 'remote', 'set-url', 'origin', str(self.root / 'missing.git'), cwd=self.a)
        original = subprocess.run
        fake = lambda args, **kw: subprocess.CompletedProcess(args, 1, '', '') if args[0] == 'gh' else original(args, **kw)
        with mock.patch.object(run.shutil, 'which', return_value='/usr/bin/gh'), mock.patch.object(run.subprocess, 'run', side_effect=fake):
            value = run._check_github()
        self.assertFalse(value['ok'])
        self.assertEqual(value['commands'], ['gh auth login', 'gh auth setup-git'])
        with mock.patch.object(run.shutil, 'which', return_value=None):
            self.assertEqual(run._check_github()['commands'][0], 'brew install gh')

    def test_claude_check_reads_login_with_the_saved_environment(self):
        run.config_path().write_text(json.dumps({'mode': 'collect', 'env': {'PATH': '/bin', 'HOME': '/h', 'CLAUDE_CONFIG_DIR': '/p q'}}))
        def fake(args, **kw):
            self.assertEqual(kw['env']['CLAUDE_CONFIG_DIR'], '/p q')
            return subprocess.CompletedProcess(args, 1, json.dumps({'loggedIn': False, 'email': 'x@example.com'}), '')
        with mock.patch.object(run.shutil, 'which', return_value='/bin/claude'), mock.patch.object(run.subprocess, 'run', side_effect=fake):
            value = run._check_claude()
        self.assertFalse(value['ok'])
        self.assertEqual(value['commands'], ["CLAUDE_CONFIG_DIR='/p q' claude auth login"])
        self.assertNotIn('example.com', json.dumps(value))
        ok = subprocess.CompletedProcess([], 0, json.dumps({'loggedIn': True}), '')
        with mock.patch.object(run.shutil, 'which', return_value='/bin/claude'), mock.patch.object(run.subprocess, 'run', return_value=ok):
            self.assertTrue(run._check_claude()['ok'])
        with mock.patch.object(run.shutil, 'which', return_value=None):
            self.assertIn('claude-code', run._check_claude()['commands'][0])


if __name__ == '__main__':
    unittest.main()

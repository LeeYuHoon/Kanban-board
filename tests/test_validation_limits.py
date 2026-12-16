import unittest
from kanban.validation_worker import arguments, ran_nothing
from kanban.workflows import Engine

class ValidationArgumentsTests(unittest.TestCase):
    def test_gradle_offline_and_no_daemon(self):
        self.assertEqual(arguments(['./gradlew','test']),['./gradlew','test','--offline','--no-daemon'])
        self.assertEqual(arguments(['gradle','test','--offline','--no-daemon']),['gradle','test','--offline','--no-daemon'])
        with self.assertRaises(ValueError):arguments(['gradle','test','--daemon'])
        with self.assertRaises(ValueError):arguments(['../gradlew','test'])
    def test_identical_failure_stops_automatic_retries(self):
        engine=object.__new__(Engine);engine._save=lambda state:state
        state=dict(retries=0,max_retries=2)
        engine._retry(state,'same test failed');self.assertEqual(state['status'],'running')
        engine._retry(state,'same test failed');self.assertEqual(state['status'],'paused');self.assertEqual(state['retries'],1)
    def test_runs_without_any_test_are_recognised(self):
        for output in ('\n-----\nRan 0 tests in 0.000s\n\nOK\n','\nRan 0 tests in 0.000s\n\nNO TESTS RAN\n',
                       'collected 0 items\n\n===== no tests ran in 0.01s =====\n','\x1b[33mno tests ran\x1b[0m\x1b[33m in 0.00s\x1b[0m\n',
                       'TAP version 13\n1..0\n# tests 0\n# pass 0\n','\u2139 tests 0\n\u2139 pass 0\n',
                       '\nrunning 0 tests\n\ntest result: ok. 0 passed; 0 failed; 0 ignored\n','?   \texample.com/a\t[no test files]\n',
                       'ok  \texample.com/a\t0.2s [no tests to run]\n','Executed 0 tests, with 0 failures\n','No tests found, exiting with code 0\n','No test files found, exiting with code 0\n'):
            self.assertTrue(ran_nothing(output),output)
        for output in ('Ran 3 tests in 0.1s\n\nOK\n','Ran 0 tests in 0.0s\nOK\nRan 12 tests in 0.1s\nOK\n','===== 4 passed in 0.1s =====\n','collected 2 items\n2 skipped in 0.1s\n',
                       'running 0 tests\nrunning 5 tests\n','?   \ta\t[no test files]\nok  \tb\t0.2s\n','?   \ta\t[no test files]\nok  \tb\t(cached)\n',
                       'build finished\n','','# tests 10\n','Tests:       7 passed, 7 total\nRan 0 tests in 0.0s\n'):
            self.assertFalse(ran_nothing(output),output)

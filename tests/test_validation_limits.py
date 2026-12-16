import unittest
from kanban.validation_worker import arguments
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

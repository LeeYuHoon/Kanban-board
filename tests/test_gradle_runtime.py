import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from kanban import gradle_runtime


class GradleRuntimeTests(unittest.TestCase):
    def test_container_has_only_workspace_and_readonly_runtime(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            with patch.dict(os.environ,{'DOCKER_HOST':'unix:///tmp/docker.sock'}), patch.object(gradle_runtime.shutil,'which',return_value='/bin/docker'), patch.object(gradle_runtime,'distribution',return_value=root/'runtime'), patch.object(gradle_runtime.subprocess,'check_output',return_value='sha256:'+'a'*64):
                args,identity=gradle_runtime.command(['gradle','test','--offline','--no-daemon'],root)
            for flag in ('--network=none','--read-only','--cap-drop=ALL','--pull=never','--security-opt=no-new-privileges'):
                self.assertIn(flag,args)
            self.assertEqual(args.count('--mount'),2)
            self.assertIn('type=bind,src='+str(root/'runtime')+',dst=/opt/gradle,readonly',args)
            self.assertNotIn('/var/run/docker.sock',' '.join(args))
            self.assertTrue(identity[2].startswith('kanban-gradle-'))

    def test_remote_engine_is_rejected(self):
        with patch.dict(os.environ,{'DOCKER_HOST':'tcp://other-host:2375'}), patch.object(gradle_runtime.shutil,'which',return_value='/bin/docker'):
            with self.assertRaisesRegex(ValueError,'local Unix'):gradle_runtime.command(['gradle','test'],Path.cwd())

    def test_no_implicit_wrapper_download(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);folder=root/'gradle/wrapper';folder.mkdir(parents=True)
            (folder/'gradle-wrapper.properties').write_text('distributionUrl=https://services.gradle.org/distributions/gradle-999.99-bin.zip')
            with patch.object(gradle_runtime.Path,'home',return_value=root):
                with self.assertRaisesRegex(ValueError,'Download'):gradle_runtime.distribution(['./gradlew','test'],root)

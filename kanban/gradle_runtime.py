"""Offline Gradle runner with private container networking and no host credentials."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import uuid


def distribution(args, workspace):
    if args[0] == 'gradle':
        executable = shutil.which('gradle')
        if executable:
            root = Path(executable).resolve().parent.parent
            if (root / 'lib').is_dir():
                return root
        raise ValueError('An installed offline Gradle distribution must be on PATH.')
    properties = workspace / 'gradle/wrapper/gradle-wrapper.properties'
    content = properties.read_text()
    match = re.search(r'gradle-([0-9][0-9.a-zA-Z-]*)-(?:bin|all)\.zip', content)
    if not match:
        raise ValueError('Cannot identify the offline Gradle wrapper version.')
    version = match.group(1)
    candidates = sorted((Path.home() / '.gradle/wrapper/dists').glob('gradle-' + version + '-*/*/gradle-' + version))
    candidates = [p for p in candidates if (p / 'bin/gradle').is_file()]
    if not candidates:
        raise ValueError('Download the selected Gradle distribution before offline validation.')
    return candidates[0].resolve()


def command(args, workspace):
    docker = shutil.which('docker')
    if not docker:
        raise ValueError('Offline Gradle validation requires a running local Docker engine.')
    # Never send project files to a remote Docker endpoint.
    endpoint = os.environ.get('DOCKER_HOST')
    if not endpoint:
        endpoint = subprocess.check_output([docker, 'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}'], text=True, timeout=10).strip()
    if not endpoint.startswith('unix://'):
        raise ValueError('Gradle validation requires a local Unix Docker socket.')
    image = os.environ.get('KANBAN_GRADLE_IMAGE', 'eclipse-temurin:25-jdk')
    image_id = subprocess.check_output([docker, '--host', endpoint, 'image', 'inspect', '--format', '{{.Id}}', image], text=True, timeout=10).strip()
    if not re.fullmatch(r'sha256:[a-f0-9]{64}', image_id):
        raise ValueError('A locally installed JDK container image is required.')
    root = distribution(args, workspace)
    if ',' in str(root) or ',' in str(workspace):
        raise ValueError('Docker mount paths cannot contain commas.')
    name = 'kanban-gradle-' + uuid.uuid4().hex
    invocation = [docker, '--host', endpoint, 'run', '--rm', '--pull=never', '--name', name,
                  '--network=none', '--read-only', '--cap-drop=ALL',
                  '--security-opt=no-new-privileges', '--pids-limit=256',
                  '--memory=2g', '--cpus=2', '--stop-timeout=1',
                  '--user', str(os.getuid()) + ':' + str(os.getgid()),
                  '--tmpfs', '/tmp:rw,nosuid,size=1g,mode=1777',
                  '--mount', 'type=bind,src=' + str(workspace) + ',dst=/workspace',
                  '--mount', 'type=bind,src=' + str(root) + ',dst=/opt/gradle,readonly',
                  '--workdir=/workspace', '--env=HOME=/tmp', '--env=GRADLE_USER_HOME=/tmp/gradle']
    if (workspace / '.git').exists():
        invocation += ['--mount', 'type=bind,src=' + str(workspace / '.git') + ',dst=/workspace/.git,readonly']
    invocation += ['--entrypoint=/opt/gradle/bin/gradle', image_id, *args[1:]]
    return invocation, (docker, endpoint, name)


def cleanup(identity):
    try:
        subprocess.run([identity[0], '--host', identity[1], 'rm', '--force', identity[2]], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=2, start_new_session=True)
    except (OSError, subprocess.TimeoutExpired):
        pass

"""Bounded metadata-only CLI protocols. No prompts, turns, or tool approvals."""
import json
import os
import selectors
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


class MetadataError(Exception):
    pass


def executable(name):
    # launchd has a smaller PATH than interactive shells.
    found = shutil.which(name)
    if found:
        return found
    for folder in (Path.home() / '.local/bin', Path('/opt/homebrew/bin'), Path('/usr/local/bin')):
        candidate = folder / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    raise MetadataError('CLI를 찾지 못했습니다. 설치 경로를 확인하세요.')


@contextmanager
def connection(command, timeout=20):
    env = dict(os.environ)
    env.pop('CLAUDECODE', None)
    env.update(DISABLE_AUTOUPDATER='1', CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1')
    with tempfile.TemporaryDirectory(prefix='kanban-models-') as directory:
        try:
            process = subprocess.Popen(command, cwd=directory, env=env, stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       start_new_session=True, bufsize=0)
        except OSError as exc:
            raise MetadataError('CLI를 실행하지 못했습니다. 설치 상태를 확인하세요.') from exc
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ)
        buffer = bytearray()
        total = 0
        deadline = time.monotonic() + timeout

        def send(value):
            # Only these metadata messages may leave this module.
            allowed = value.get('method') in ('initialize', 'initialized', 'model/list') or (
                value.get('type') == 'control_request' and value.get('request', {}).get('subtype') == 'initialize')
            if not allowed:
                raise MetadataError('목록 조회 외 요청은 허용하지 않습니다.')
            try:
                process.stdin.write((json.dumps(value) + '\n').encode())
            except OSError as exc:
                raise MetadataError('CLI 연결이 종료되었습니다.') from exc

        def receive(matches):
            nonlocal total
            while True:
                while b'\n' in buffer:
                    raw, _, remaining = buffer.partition(b'\n')
                    buffer[:] = remaining
                    try:
                        value = json.loads(raw)
                    except ValueError:
                        continue
                    if isinstance(value, dict) and matches(value):
                        return value
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise MetadataError('모델 목록 조회 시간이 초과되었습니다.')
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    raise MetadataError('CLI가 목록을 반환하지 않았습니다. 로그인·버전을 확인하세요.')
                total += len(chunk)
                if total > 4 * 1024 * 1024:
                    raise MetadataError('모델 목록 응답이 너무 큽니다.')
                buffer.extend(chunk)
        try:
            yield send, receive
        finally:
            selector.close()
            # Own process group only. Also stop descendants after timeout/early exit.
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            process.stdin.close()
            process.stdout.close()


def claude_metadata():
    command = [executable('claude'), '--print', '--input-format', 'stream-json',
               '--output-format', 'stream-json', '--verbose', '--safe-mode',
               '--no-session-persistence', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}',
               '--settings', '{"disableAllHooks":true}', '--tools', '']
    # This is the initialize exchange used by the Agent SDK's supportedModels().
    # stdin stays open; no user message (including an empty prompt) is ever sent.
    with connection(command) as (send, receive):
        send({'type': 'control_request', 'request_id': 'kanban-models',
              'request': {'subtype': 'initialize', 'hooks': {}, 'agents': {}, 'skills': []}})
        result = receive(lambda x: x.get('type') == 'control_response' and
                         x.get('response', {}).get('request_id') == 'kanban-models')['response']
        if result.get('subtype') != 'success':
            raise MetadataError('Claude 목록 조회에 실패했습니다. 로그인·CLI 버전을 확인하세요.')
        return result.get('response', {}).get('models')


def codex_metadata():
    command = [executable('codex'), 'app-server', '--listen', 'stdio://',
               '-c', 'analytics.enabled=false']
    with connection(command) as (send, receive):
        send({'id': 1, 'method': 'initialize', 'params': {
            'clientInfo': {'name': 'kanban-model-catalog', 'version': '1.0'}}})
        first = receive(lambda x: x.get('id') == 1)
        if 'error' in first:
            raise MetadataError('Codex 초기화에 실패했습니다. 로그인·CLI 버전을 확인하세요.')
        send({'method': 'initialized'})
        models, cursor, seen = [], None, set()
        for page in range(20):
            params = {'limit': 100, 'includeHidden': False}
            if cursor:
                params['cursor'] = cursor
            request_id = page + 2
            send({'id': request_id, 'method': 'model/list', 'params': params})
            response = receive(lambda x: x.get('id') == request_id)
            result = response.get('result')
            if not isinstance(result, dict) or not isinstance(result.get('data'), list):
                raise MetadataError('Codex 모델 목록을 확인하지 못했습니다.')
            models.extend(result['data'])
            cursor = result.get('nextCursor')
            if not cursor:
                return models
            if not isinstance(cursor, str) or cursor in seen or len(cursor) > 4096:
                break
            seen.add(cursor)
        raise MetadataError('Codex 모델 목록이 완전하지 않아 기존 목록을 유지합니다.')

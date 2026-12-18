"""Supervise one CLI. Parent pipe EOF stops the process tree even on server crash."""
import json
import os
import selectors
import shutil
import signal
import subprocess
import sys
import time
import tempfile
from pathlib import Path

from . import executions as runs
from .model_transport import executable
from .store import Store, now


def command(run):
    edit = run['mode'] == 'worktree' and run.get('write_allowed',1)
    if run['tool'] == 'validator' and run['validation_args'].startswith('{'):
        settings=json.loads(run['validation_args'])
        if 'browser_suite' in settings:
            from .browser_suite import command as suite_command
            return suite_command(settings['browser_suite'])
        return [sys.executable,'-m','kanban.browser_check',run['validation_args'],run['base_commit'] or '',run['browser_folder']]
    if run['tool'] == 'validator':
        return [sys.executable,'-m','kanban.validation_worker',run['validation_args']]
    if run['tool'] == 'ollama':
        return [sys.executable,'-m','kanban.ollama_worker',run['model'],run['effort'],'write' if edit else 'read',*run.get('images',[])]
    if run['tool'] == 'codex':
        args = [executable('codex'), '-a', 'never', 'exec', '--json', '--color', 'never',
                '--ignore-user-config', '--ignore-rules', '--disable', 'hooks',
                '--sandbox', 'workspace-write' if edit else 'read-only',
                '-c', 'sandbox_workspace_write.network_access=false',
                '-c', 'shell_environment_policy.inherit="core"', '--skip-git-repo-check']
        if run['effort'] != 'default':
            args += ['-c', 'model_reasoning_effort=' + json.dumps(run['effort'])]
        if run['model']:
            args += ['--model', run['model']]
        for index,server in enumerate(run.get('mcp_servers',[])):
            prefix='mcp_servers.'+server['name']
            args+=['-c',prefix+'.command='+json.dumps(sys.executable),'-c',prefix+'.args='+json.dumps([str(Path(__file__).with_name('mcp_launcher.py')),run['mcp_config'],str(index)]),'-c',prefix+'.default_tools_approval_mode="approve"','-c',prefix+'.required=true','-c',prefix+'.enabled=true','-c',prefix+'.startup_timeout_sec=20','-c',prefix+'.tool_timeout_sec=20']
        if run.get('images'):
            args.append('--image=' + ','.join(run['images']))
        return args + ['-']
    args = [executable('claude'), '--print', '--output-format', 'stream-json', '--verbose',
            '--include-partial-messages', '--safe-mode', '--restricted', '--strict-mcp-config',
            '--mcp-config', '{"mcpServers":{}}', '--settings', '{"disableAllHooks":true}',
            '--permission-mode', 'acceptEdits' if edit else 'dontAsk', '--permission-prompts', 'none',
            '--tools', 'Read,Glob,Grep,Edit,Write' if edit else 'Read,Glob,Grep',
            '--allowedTools', 'Read,Glob,Grep,Edit,Write' if edit else 'Read,Glob,Grep',
            '--max-turns', '30', '--prompt-suggestions', 'false']
    # Read access to the report folder and to copies of this prompt's images, nothing else outside the work copy.
    for folder in dict.fromkeys(str(Path(image).parent) for image in run.get('images',[])):
        args += ['--add-dir', folder]
    if run['effort'] != 'default':
        args += ['--effort', run['effort']]
    if run['model']:
        args += ['--model', run['model']]
    if run.get('mcp_servers'):
        args.remove('--safe-mode')
        args += ['--disable-slash-commands', '--setting-sources', '']
        args[args.index('--settings')+1]=json.dumps(dict(disableAllHooks=True,claudeMdExcludes=['**'],autoMemoryEnabled=False))
        config={'mcpServers':{server['name']:dict(command=sys.executable,args=[str(Path(__file__).with_name('mcp_launcher.py')),run['mcp_config'],str(index)]) for index,server in enumerate(run['mcp_servers'])}}
        args[args.index('--mcp-config')+1]=json.dumps(config)
        args[args.index('--allowedTools')+1]+=','+','.join('mcp__'+s['name']+'__*' for s in run['mcp_servers'])
    return args


def discard(project, workspace):
    """Remove a work copy that could not be completed, and its registration in the original repository."""
    try:
        runs.git(project, 'worktree', 'remove', '--force', '--force', str(workspace), timeout=60)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        shutil.rmtree(workspace, ignore_errors=True)


def prepare(store, run):
    project = Path(run['project'])
    parent = runs.detail(store,run['parent_run']) if run.get('parent_run') else None
    if parent and parent['mode']=='worktree':
        workspace,base=Path(parent['workspace']),parent['base_commit']
        expected=store.path.resolve().parent/'workspaces'/(parent.get('workspace_key') or parent['id'])
        if workspace.resolve()!=expected.resolve() or not workspace.is_dir():
            raise ValueError('이전 작업본을 찾을 수 없습니다.')
        if runs.git(workspace,'rev-parse','HEAD')!=base:
            raise ValueError('작업본 기준 커밋이 변경되었습니다. 자동으로 이어받지 않습니다.')
    elif run['mode'] == 'read-only':
        workspace, base = project, None
    else:
        from .git_setup import baseline
        base = baseline(project, store.path.resolve().parent,
                        lambda message: runs.append(store, run['id'], 'system', message))
        workspace = store.path.resolve().parent / 'workspaces' / run['id']
        # Persist before creation so even a failed worktree remains discoverable.
        with store.connect() as db:
            db.execute('UPDATE workspace_runs SET workspace=?,base_commit=? WHERE id=?', (str(workspace), base, run['id']))
        try:
            runs.git(project, 'worktree', 'add', '--detach', str(workspace), base, timeout=300)
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            # A half-made copy must not become the parent of a later run.
            discard(project, workspace)
            with store.connect() as db:
                db.execute("UPDATE workspace_runs SET workspace='',base_commit=NULL WHERE id=?", (run['id'],))
            if isinstance(exc, subprocess.TimeoutExpired):
                raise ValueError('작업본을 5분 안에 만들지 못했습니다. 잠시 후 다시 시도하세요.') from None
            raise
    # No project-local Codex config may silently enable external tools or change sandbox policy.
    if run['tool'] == 'codex':
        for parent in (workspace, *workspace.parents):
            if parent == Path.home():
                continue  # --ignore-user-config handles this source.
            if (parent / '.codex/config.toml').exists():
                raise ValueError('별도 Codex 실행 설정이 있는 프로젝트는 현재 지원하지 않습니다.')
    with store.connect() as db:
        db.execute('UPDATE workspace_runs SET workspace=?,base_commit=? WHERE id=?', (str(workspace), base, run['id']))
    return workspace


def main(db_path, run_id, lock_fd, *workspace_locks):
    store = Store(db_path)
    run = runs.detail(store, run_id)
    stopped = False
    proc = None
    tool_temporary = None
    image_temporary = None
    def stop(*_):
        nonlocal stopped
        stopped = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    selector = selectors.DefaultSelector()
    os.set_blocking(sys.stdin.fileno(), False)
    selector.register(sys.stdin, selectors.EVENT_READ, 'parent')
    success, failed, session_id = False, False, None
    reason = None
    buffers = {'stdout': bytearray(), 'stderr': bytearray()}
    size, start, stop_at = 0, time.monotonic(), None

    def event(line):
        nonlocal success, failed, session_id
        previous_session = session_id
        runs.append(store, run_id, 'stdout', line.decode('utf-8', 'replace'))
        try:
            value = json.loads(line)
        except ValueError:
            return
        if not isinstance(value, dict):
            return
        if (run['tool'], value.get('type')) in (('codex','turn.completed'), ('claude','result')):
            runs.record_usage(store,run_id,value.get('usage'))
        if run['tool'] in ('codex','ollama','validator'):
            if value.get('type') == 'thread.started':
                session_id = value.get('thread_id')
            if value.get('type') == 'turn.completed':
                success = True
            if value.get('type') == 'turn.failed':
                failed = True
        else:
            session_id = value.get('session_id') or session_id
            if value.get('type') == 'result':
                success = not value.get('is_error') and value.get('subtype') == 'success'
                failed = not success
        # Classify explicit provider error events, never normal assistant text.
        if value.get('type') in ('error','turn.failed') or (value.get('type')=='result' and value.get('is_error')):
            from .execution_errors import classify
            kind=classify(value)
            if kind:
                with store.connect() as db:db.execute('UPDATE workspace_runs SET failure_kind=? WHERE id=?',(kind,run_id))
        if session_id != previous_session and isinstance(session_id, str) and len(session_id) <= 160:
            with store.connect() as db:
                db.execute('UPDATE workspace_runs SET session_id=? WHERE id=?', (session_id, run_id))

    try:
        workspace = prepare(store, run)
        from . import browser_check
        run['base_commit'],run['browser_folder']=runs.detail(store,run_id)['base_commit'],str(browser_check.folder(store,run_id))
        run['images']=browser_check.images(store,run)
        from .tool_runtime import descriptors
        run['mcp_servers']=descriptors(store,json.loads(run.get('manifest_snapshot') or '{}'),run['role'])
        if run['mcp_servers']:
            tool_temporary=tempfile.TemporaryDirectory(prefix='kanban-tool-config-')
            config=Path(tool_temporary.name)/'runtime.json'
            config.write_text(json.dumps(dict(servers=run['mcp_servers'],workspace=str(workspace),write=run['mode']=='worktree' and bool(run.get('write_allowed',1)))))
            run['mcp_config']=str(config)
        if selector.select(0):
            stopped = True
        if stopped:
            runs.finish(store, run_id, 'stopped', error='실행 준비 중 중단했습니다.')
            return
        roles = {'plan': '설계', 'code': '구현', 'test': '테스트', 'review': '검수'}
        from .task_routing import prompt as tools_prompt
        from .policies import prompt as policy_prompt
        common_rules = policy_prompt(json.loads(run.get('policy_snapshot') or '{}'))
        prompt = ('당신은 ' + roles[run['role']] + ' 담당입니다. 아래 목표를 수행하세요.\n'
                  + ('현재 폴더는 별도 Git 작업본입니다. 이 폴더 안에서만 수정하고 원본 반영·커밋·푸시는 하지 마세요.\n'
                     if run['mode'] == 'worktree' and run.get('write_allowed',1) else '읽기 전용 작업입니다. 파일을 수정하거나 외부 작업을 실행하지 마세요.\n')
                  + '허용되지 않은 작업이 필요하면 이유를 답변에 적으세요.\n\n' + common_rules + tools_prompt(json.loads(run.get('manifest_snapshot') or '{}'),run['role']) + run['goal'] + '\n\n' + run.get('handoff',''))
        if run['tool'] != 'validator':
            from . import attachments
            # A direct run that continues another one receives its answers, so it also receives the images it was asked about.
            earlier = runs.detail(store,run['parent_run'])['instruction'] if run.get('parent_run') and not run.get('flow_id') else ''
            image_temporary = tempfile.TemporaryDirectory(prefix='kanban-images-')
            copies,note,problem = attachments.deliver(store,prompt,Path(image_temporary.name).resolve(),earlier)
            run['images'] += copies
            prompt += note
            if problem:runs.append(store,run_id,'system',problem)
        # Evidence of delivery, written when the prompt is final: the same pinned rules reach every
        # host through this one prompt; only the command-line adapter differs per host.
        import hashlib
        snapshot = json.loads(run.get('policy_snapshot') or '{}')
        edit = run['mode'] == 'worktree' and bool(run.get('write_allowed', 1))
        delivery = dict(adapter=run['tool'], access='write' if edit else 'read',
                        policy_version=snapshot.get('version'), policy_sha256=snapshot.get('sha256'),
                        policy_in_prompt=None if run['tool'] == 'validator' else bool(common_rules) and common_rules in prompt,
                        prompt_bytes=None if run['tool'] == 'validator' else len(prompt.encode()), sent_at=None,
                        prompt_sha256=None if run['tool'] == 'validator' else hashlib.sha256(prompt.encode()).hexdigest(),
                        prepared_at=now())
        with store.connect() as db:
            db.execute('UPDATE workspace_runs SET delivery=? WHERE id=?', (json.dumps(delivery, ensure_ascii=False), run_id))
        env = dict(os.environ)
        env.pop('CLAUDECODE', None)
        env.update(DISABLE_AUTOUPDATER='1', CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1')
        env.pop('KANBAN_MCP_CONFIG',None)
        from .dependencies import PROJECT
        env.pop(PROJECT,None)
        if run['tool'] == 'validator':env[PROJECT]=run['project']
        if run.get('mcp_config'):env['KANBAN_MCP_CONFIG']=run['mcp_config']
        proc = subprocess.Popen(command(run), cwd=workspace, env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        # Nonblocking input keeps cancellation responsive even if a broken CLI
        # never reads a long prompt from its stdin.
        prompt_bytes, prompt_offset = prompt.encode(), 0
        os.set_blocking(proc.stdin.fileno(), False)
        selector.register(proc.stdin, selectors.EVENT_WRITE, 'input')
        with store.connect() as db:
            db.execute("UPDATE workspace_runs SET status='running' WHERE id=? AND status='preparing'", (run_id,))
        for channel in buffers:
            stream = getattr(proc, channel)
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, channel)
        open_streams = 2
        while open_streams or proc.poll() is None:
            if time.monotonic() - start > 1800:
                reason = '30분 실행 제한에 도달했습니다.'
                stopped = True
            if stopped and stop_at is None:
                stop_at = time.monotonic()
                # Worker and CLI share this group. Our handler records the signal; CLI receives it too.
                os.killpg(os.getpgrp(), signal.SIGTERM)
            if stop_at is not None and time.monotonic() - stop_at > 3:
                for channel, pending in buffers.items():
                    if pending:
                        runs.append(store, run_id, channel, pending.decode('utf-8', 'replace'))
                        pending.clear()
                runs.finish(store, run_id, 'stopped', error=reason or '사용자가 실행을 중단했습니다.')
                if tool_temporary:
                    from .tool_runtime import cleanup_groups
                    cleanup_groups(tool_temporary.name)
                os.killpg(os.getpgrp(), signal.SIGKILL)
            for key, _ in selector.select(0.25):
                channel = key.data
                if channel == 'input':
                    try:
                        prompt_offset += os.write(proc.stdin.fileno(), prompt_bytes[prompt_offset:])
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        prompt_offset = len(prompt_bytes)
                        delivery = None  # the CLI closed its input early: the prompt was not fully sent
                    if prompt_offset == len(prompt_bytes):
                        selector.unregister(proc.stdin)
                        proc.stdin.close()
                        if delivery is not None:
                            # Only now has the CLI been given the whole prompt, rules included.
                            delivery['sent_at'] = now()
                            with store.connect() as db:
                                db.execute('UPDATE workspace_runs SET delivery=? WHERE id=?', (json.dumps(delivery, ensure_ascii=False), run_id))
                    continue
                chunk = os.read(key.fileobj.fileno(), 65536)
                if channel == 'parent':
                    if not chunk:
                        stopped = True
                        selector.unregister(key.fileobj)
                    continue
                if not chunk:
                    selector.unregister(key.fileobj)
                    open_streams -= 1
                    if buffers[channel]:
                        if channel == 'stdout':
                            event(bytes(buffers[channel]))
                        else:
                            runs.append(store, run_id, channel, buffers[channel].decode('utf-8', 'replace'))
                        buffers[channel].clear()
                    continue
                size += len(chunk)
                buffers[channel].extend(chunk)
                while b'\n' in buffers[channel]:
                    line, _, rest = buffers[channel].partition(b'\n')
                    buffers[channel][:] = rest
                    if channel == 'stdout':
                        event(line + b'\n')
                    else:
                        runs.append(store, run_id, channel, (line + b'\n').decode('utf-8', 'replace'))
                if len(buffers[channel]) > 4 * 1024 * 1024 or size > 50 * 1024 * 1024:
                    reason = '출력 제한에 도달해 중단했습니다. 받은 출력은 기록에 남습니다.'
                    runs.append(store, run_id, channel, buffers[channel].decode('utf-8', 'replace'))
                    buffers[channel].clear()
                    stopped = True
        code = proc.wait()
        status = 'stopped' if stopped else 'succeeded' if code == 0 and success and not failed else 'failed'
        runs.finish(store, run_id, status, code, reason or ('정상 완료 신호를 받지 못했습니다. 출력을 확인하세요.' if status == 'failed' else None))
    except Exception as exc:
        runs.append(store, run_id, 'system', str(exc) if isinstance(exc, ValueError) else '실행 중 오류가 발생했습니다.')
        runs.finish(store, run_id, 'stopped' if stopped else 'failed', error=str(exc) if isinstance(exc, ValueError) else 'CLI·작업 폴더·로그인을 확인하세요.')
    finally:
        selector.close()
        # End any background descendants; never leave a model/tool running after the supervisor.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            os.killpg(os.getpgrp(), signal.SIGTERM)
        except ProcessLookupError:
            pass
        if proc:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                if tool_temporary:
                    from .tool_runtime import cleanup_groups
                    cleanup_groups(tool_temporary.name)
                os.killpg(os.getpgrp(), signal.SIGKILL)
        if tool_temporary:
            from .tool_runtime import cleanup_groups
            cleanup_groups(tool_temporary.name)
            tool_temporary.cleanup()
        if image_temporary:image_temporary.cleanup()
        # Kill the entire isolated group after persisting the terminal status. This also
        # reaps descendants that ignore TERM after their direct parent has already exited.
        # Keep the slot locked until this final group exit; no overlapping next run.
        os.killpg(os.getpgrp(), signal.SIGKILL)


if __name__ == '__main__':
    main(*sys.argv[1:])

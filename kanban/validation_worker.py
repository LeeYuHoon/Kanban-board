"""Run a user-selected validation command in a macOS filesystem/network sandbox."""
import codecs
import json
import os
import re
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

ALLOWED={'python3','python','pytest','node','npm','pnpm','yarn','bun','cargo','go','make','swift','xcodebuild','gradle','./gradlew'}


def arguments(value):
    if not isinstance(value,list) or not 1<=len(value)<=40 or any(not isinstance(v,str) or len(v)>1000 or '\x00' in v for v in value):
        raise ValueError('검증 명령 인수를 확인하세요.')
    if value[0] not in ALLOWED:raise ValueError('지원 검증 도구: '+', '.join(sorted(ALLOWED)))
    if value[0] in ('gradle','./gradlew'):
        if len(value)>38 or '--daemon' in value or '--refresh-dependencies' in value:raise ValueError('Gradle 검증은 오프라인·데몬 없이 실행합니다.')
        value=[*value,*[flag for flag in ('--offline','--no-daemon') if flag not in value]]
    return value


# What common test runners print when they ran nothing, and when they did run something.
NO_TESTS=re.compile(r"""^Ran\ 0\ tests\ in|^NO\ TESTS\ RAN|^=*\s*no\ tests\ ran\ in|^collected\ 0\ items|^(?:\#|ℹ)\ tests\ 0\s*$
    |^running\ 0\ tests|\[no\ test\ files\]|no\ tests\ to\ run|\bExecuted\ 0\ tests|^\s*No\ test(?:s|\ files)\ found""",re.M|re.X)
SOME_TESTS=re.compile(r"""^Ran\ [1-9]\d*\ tests?\ in|^collected\ [1-9]|^(?:\#|ℹ)\ tests\ [1-9]|^running\ [1-9]\d*\ tests?|\bExecuted\ [1-9]\d*\ tests?
    |\b[1-9]\d*\ (?:passed|failed|passing|failing|skipped)\b|^(?:---\ )?(?:PASS|FAIL):|^ok\s+\S+\s+(?:[\d.]+s|\(cached\))(?!.*\[no\ tests)""",re.M|re.X)


def ran_nothing(output):
    """True only when a known runner says it ran no test and no other runner in the output ran one."""
    output=re.sub(r'\x1b\[[0-9;]*m','',output)
    return bool(NO_TESTS.search(output)) and not SOME_TESTS.search(output)


def profile(workspace,temporary,folders=()):
    """`folders` are the few places outside the work copy a tool is read from (see dependencies.py)."""
    workspace=str(Path(workspace).resolve());temporary=str(Path(temporary).resolve())
    expression='(version 1) (allow default) (deny network*) '
    expression+='(deny file-read-data (subpath "/Users") (subpath "/Volumes") (subpath "/private/tmp") (subpath "/private/var/folders")) '
    expression+='(allow file-read-data (subpath '+json.dumps(workspace)+') (subpath '+json.dumps(temporary)+')) '
    if folders:expression+='(allow file-read-data '+' '.join('(subpath '+json.dumps(folder)+')' for folder in folders)+') '
    expression+='(deny file-write*) (allow file-write* (subpath '+json.dumps(workspace)+') (subpath '+json.dumps(temporary)+')) '
    expression+='(allow file-write* (literal "/dev/null")) '
    expression+='(deny file-write* (literal '+json.dumps(str(Path(workspace)/'.git'))+'))'
    return expression



def emit(value):print(json.dumps(value,ensure_ascii=False),flush=True)


def main(argv):
    if __package__:from . import dependencies
    else:import dependencies
    project=os.environ.pop(dependencies.PROJECT,None)
    args=arguments(json.loads(argv))
    if args[0]=='./gradlew':
        wrapper=Path.cwd()/'gradlew'
        if wrapper.is_symlink() or not wrapper.is_file() or wrapper.resolve().parent!=Path.cwd().resolve():raise ValueError('프로젝트 루트의 실제 gradlew 파일을 사용하세요.')
    container=None
    if args[0] in ('gradle','./gradlew'):
        if __package__:from . import gradle_runtime
        else:import gradle_runtime
        invocation,container=gradle_runtime.command(args,Path.cwd().resolve())
        def stop(signum,frame):
            gradle_runtime.cleanup(container)
            raise SystemExit(128+signum)
        signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    executable,folders=(None,[]) if container else dependencies.environment(args,project);sandbox=shutil.which('sandbox-exec')
    if not container and (not executable or not sandbox):raise ValueError('검증 도구 또는 macOS sandbox-exec를 찾지 못했습니다.')
    with tempfile.TemporaryDirectory(prefix='kanban-check-') as temporary,dependencies.packages(None if container else project,Path.cwd()) as copied:
        if copied:emit({'type':'item.completed','item':{'type':'command_output','text':'원본에 설치된 패키지를 검증용으로 복제했습니다: '+', '.join(copied)+'\n'}})
        if project and executable and executable.startswith(str(Path(project))+os.sep):emit({'type':'item.completed','item':{'type':'command_output','text':'프로젝트의 가상환경으로 실행합니다: '+str(Path(executable).relative_to(project))+'\n'}})
        env=dict(os.environ,TMPDIR=temporary,PYTHONDONTWRITEBYTECODE='1',npm_config_cache=temporary,npm_config_userconfig='/dev/null',GRADLE_USER_HOME=str(Path(temporary)/'gradle'))
        env.pop('PYTHONPATH',None)
        invocation=invocation if container else [sandbox,'-p',profile(Path.cwd(),temporary,folders),executable,*args[1:]]
        process=subprocess.Popen(invocation,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        tail=bytearray();count=0;decoder=codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            chunk=process.stdout.read1(16384)
            if not chunk:break
            count+=len(chunk);tail.extend(chunk);tail[:]=tail[-200000:]
            # Preserve all received validation output in the ordinary run event journal.
            emit({'type':'item.completed','item':{'type':'command_output','text':decoder.decode(chunk)}})
            if count>8*1024*1024:
                process.terminate()
                if container:gradle_runtime.cleanup(container)
                raise ValueError('검증 출력이 8MB를 넘었습니다.')
        last=decoder.decode(b'',final=True)
        if last:emit({'type':'item.completed','item':{'type':'command_output','text':last}})
        code=process.wait()
        if container:gradle_runtime.cleanup(container)
        emit({'type':'item.completed','item':{'type':'command_execution','command':' '.join(args),'exit_code':code,'aggregated_output':tail.decode('utf-8','replace')}})
        error={'message':'검증 명령 종료 코드 '+str(code)}
        output=tail.decode('utf-8','replace')
        if args[0] in ('gradle','./gradlew') and 'FileLockContentionHandler' in output and 'Operation not permitted' in output:
            error=dict(code='validation_environment',message='Gradle 내부 잠금 소켓이 현재 네트워크 차단 정책과 충돌합니다. 코드 수정으로 해결할 수 없습니다. 별도 격리 실행 환경을 준비하세요.')
        reason=dependencies.missing(output,Path.cwd(),args) if code and not container else None
        if reason:error=dict(code='validation_environment',message=reason)
        # unittest (3.12+) and pytest exit with 5 when there is no test. Nothing is broken then, so there
        # is nothing for the AI to fix; the caller must still not present it as a passed check.
        empty=code in (0,5) and count<=200000 and ran_nothing(output)
        if empty:
            emit({'type':'item.completed','item':{'type':'command_output','text':'실행된 테스트가 0건입니다. 검증 통과로 세지 않습니다.\n'}})
            emit({'type':'turn.completed','tests':0});return 0
        emit({'type':'turn.completed'} if code==0 else {'type':'turn.failed','error':error})
        return code


if __name__=='__main__':
    try:sys.exit(main(sys.argv[1]))
    except Exception as exc:
        emit({'type':'turn.failed','error':{'code':'validation_environment','message':str(exc)[:500]}});sys.exit(1)

"""Run opted-in Kanban browser unittests against a disposable Google Chrome.

Only the installed worker starts Chrome. The project and its test code run in a
second sandbox with a private HTTP listener and CDP pipes, never in this process.
"""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile

from . import browser_check as browser
from .validation_worker import emit


def module_name(args):
    if not isinstance(args, list) or len(args)!=4 or args[:3]!=['python3','-m','unittest']:
        return None
    name=args[3]
    if isinstance(name,str) and re.fullmatch(r'tests\.test_browser_[a-z][a-z0-9_]{0,48}',name):
        return name


def flag(module):
    return 'KANBAN_TEST_'+module[len('tests.test_browser_'):].upper()+'_CHROME'


def selected(state, workspace):
    from .automation import automatic
    name=module_name(state['validation'])
    if not name or not automatic(state):
        return False
    root=Path(workspace).resolve()
    path=root/'tests'/(name.split('.')[1]+'.py')
    # A normal test command with no explicit Chrome opt-in stays unchanged.
    return (path.resolve()==path and path.is_file() and path.stat().st_size<=1024*1024
            and (root/'kanban/browser_check.py').is_file() and flag(name).encode() in path.read_bytes())


def command(args):
    if not module_name(args):
        raise ValueError('브라우저 시험 모듈을 확인하세요.')
    # The working directory is untrusted. Import the installed supervisor only.
    bootstrap=('import sys; sys.path.insert(0,sys.argv[1]); '
               'from kanban.browser_suite import main; sys.exit(main(sys.argv[2]))')
    return [sys.executable,'-I','-B','-c',bootstrap,str(Path(__file__).resolve().parents[1]),args[3]]


def execute(module, workspace, temporary):
    chrome=next((p for p in browser.CHROME[:2] if os.access(p,os.X_OK)),None)
    if not chrome:
        raise browser.Environment('Google Chrome을 찾지 못했습니다.')
    work=temporary/'tests'
    work.mkdir()
    copy=work/'project'
    size=0
    for base, dirs, files in os.walk(workspace):
        dirs[:]=[d for d in dirs if d!='.git']
        size+=sum(os.lstat(os.path.join(base,f)).st_size for f in files)
        if size>browser.MAX_COPY:
            raise browser.Environment('브라우저 시험 사본 한도 300MB를 넘었습니다.')
    shutil.copytree(workspace,copy,symlinks=True,ignore=shutil.ignore_patterns('.git','__pycache__'))
    env=dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin',
             HOME=str(work),TMPDIR=str(work),LANG='en_US.UTF-8',KANBAN_CHROME=chrome)
    env[flag(module)]='1'
    from .dependencies import tool_folders
    node=shutil.which('node')
    if node:
        env['PATH']=str(Path(node).parent)+os.pathsep+env['PATH']
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0))
        listener.listen()
        port=listener.getsockname()[1]
        profile=browser.server_profile(copy,work,port,tool_folders('node',sys.executable,chrome))
        profile+=' (deny mach-lookup (global-name "com.apple.pasteboard.1"))'
        client=browser.Chrome(str(temporary),port,executable=chrome)
        try:
            descriptors=(listener.fileno(),client.source,client.out)
            args=['/usr/bin/sandbox-exec','-p',profile,sys.executable,'-I','-B',
                  '-c',CHILD,module,*map(str,descriptors)]
            with tempfile.TemporaryFile() as log:
                result=subprocess.run(args,pass_fds=descriptors,cwd=copy,env=env,timeout=180,
                                      stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
                log.seek(max(0,log.tell()-12000))
                return result.returncode,log.read().decode('utf-8','replace')
        finally:
            client.close()


def main(module):
    try:
        if not module_name(['python3','-m','unittest',module]):
            raise ValueError('잘못된 시험 모듈입니다.')
        with tempfile.TemporaryDirectory(prefix='k-suite-') as tmp:
            code,output=execute(module,Path.cwd(),Path(tmp).resolve())
        text=output+'\nGoogle Chrome 격리 시험 · '+module+' · '+flag(module)+'=1'
        emit(dict(type='item.completed',item=dict(type='command_execution',command=module,
                  exit_code=code,aggregated_output=text)))
        if code==0 and re.search(r'Google Chrome contexts: [1-9][0-9]*\s*$',output):
            emit(dict(type='turn.completed'))
            return 0
        if code==1 and 'FAILED (' in output:
            emit(dict(type='turn.failed',error=dict(message='Chrome 시험에서 실패가 발견됐습니다.')))
            return 1
        raise browser.Environment('Chrome 시험이 누락되었거나 실행 환경을 준비하지 못했습니다.')
    except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
        emit(dict(type='turn.failed',error=dict(code='validation_environment',message=str(exc)[:600])))
        return 2


# Only this adapter imports the candidate. Give each check a separate browser
# context so previous connections, caches and storage cannot cross fixtures.
CHILD=r"""
import http.server, os, resource, socket, sys, unittest
resource.setrlimit(resource.RLIMIT_FSIZE,(16*1024*1024,16*1024*1024))
module=sys.argv[1]
listener,source,out=map(int,sys.argv[2:])
sys.argv=sys.argv[:1]
sys.path.insert(0,os.getcwd())
from kanban import browser_check as b
bind=http.server.HTTPServer.server_bind
def fixture_bind(self):
    if self.server_address!=('127.0.0.1',0):
        return bind(self)
    self.socket.close()
    self.socket=socket.fromfd(listener,socket.AF_INET,socket.SOCK_STREAM)
    self.server_address=self.socket.getsockname()
    self.server_name,self.server_port=self.server_address
http.server.HTTPServer.server_bind=fixture_bind

class Attached(b.Chrome):
    opened=0
    def __init__(self,temporary,port):
        self.number,self.buffer,self.events=0,b'',[]
        self.source,self.out=source,out
        self.context=self.call('Target.createBrowserContext')['browserContextId']
        Attached.opened+=1

    def call(self,method,session=None,seconds=20,**params):
        if method=='Target.createTarget':
            params.setdefault('browserContextId',self.context)
        return super().call(method,session,seconds,**params)

    def close(self):
        self.call('Target.disposeBrowserContext',browserContextId=self.context)

b.Chrome=Attached
suite=unittest.defaultTestLoader.loadTestsFromName(module)
result=unittest.TextTestRunner(verbosity=2).run(suite)
print('Google Chrome contexts:',Attached.opened)
if not result.wasSuccessful():
    sys.exit(1)
if not Attached.opened or not result.testsRun or result.skipped:
    sys.exit(2)
"""

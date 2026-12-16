"""Only explicitly pinned MCP bundles are launched, without ambient credentials."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
from . import tool_registry
from .mcp_client import Client
from .validation_worker import profile


def descriptors(store,manifest,role):
    result=[]
    for selection in manifest.get('selections',[]):
        if selection['role']!=role or selection.get('kind')!='mcp':continue
        release=tool_registry.release(store,selection['release_id']);root=tool_registry.verify(store,release)
        if release['digest']!=selection['digest']:raise ValueError('Pinned MCP bundle digest changed')
        args=release['entrypoint']
        if len(args)<2 or args[0] not in ('python3','node') or args[1] not in release['files']:raise ValueError('MCP entrypoint must be a bundled Python/Node file')
        if set(release['permissions'])-{'project.read','project.write'}:raise ValueError('MCP runtime supports workspace read/write permissions only')
        result.append(dict(name='tool_'+release['id'][:12],root=str(root),entrypoint=args,permissions=release['permissions']))
    return result


def launch(descriptor,workspace,write,temporary,new_session=False):
    runtime=shutil.which(descriptor['entrypoint'][0]);sandbox=shutil.which('sandbox-exec')
    if not runtime or not sandbox:raise ValueError('MCP sandbox/runtime unavailable')
    root=Path(descriptor['root']).resolve(strict=True);workspace=Path(workspace).resolve(strict=True)
    permissions=set(descriptor['permissions'])
    if 'project.read' not in permissions:raise ValueError('MCP project.read permission is required')
    policy=profile(workspace,temporary)+' (allow file-read-data (subpath '+json.dumps(str(root))+'))'
    if not write or 'project.write' not in permissions:policy+=' (deny file-write* (subpath '+json.dumps(str(workspace))+'))'
    args=descriptor['entrypoint']
    env=dict(PATH=os.environ.get('PATH','/usr/bin:/bin'),HOME=temporary,TMPDIR=temporary,PYTHONDONTWRITEBYTECODE='1')
    return subprocess.Popen([sandbox,'-p',policy,runtime,str(root/args[1]),*args[2:]],cwd=workspace,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=new_session)


class Session:
    def __init__(self,descriptors,workspace,write):
        self.stack=ExitStack();self.schemas=[];self.calls={}
        try:
            for descriptor in descriptors:
                temporary=self.stack.enter_context(tempfile.TemporaryDirectory(prefix='kanban-mcp-'))
                config=Path(temporary)/'runtime.json';config.write_text(json.dumps(dict(servers=[descriptor],workspace=str(workspace),write=write)))
                process=subprocess.Popen([sys.executable,'-m','kanban.mcp_launcher',str(config),'0'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
                self.stack.callback(self.stop,process,config)
                client=Client(process);self.stack.callback(client.close)
                for index,tool in enumerate(client.tools()):
                    name=descriptor['name']+'_'+str(index)
                    self.schemas.append(dict(type='function',function=dict(name=name,description=(tool.get('description') or tool['name'])[:2000],parameters=tool['inputSchema'])))
                    self.calls[name]=(client,tool['name'])
        except Exception:self.close();raise
    @staticmethod
    def stop(process,config):
        try:process.stdin.close()
        except (OSError,ValueError):pass
        try:process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:process.wait(timeout=2)
            except subprocess.TimeoutExpired:process.kill();process.wait()
        process.stdout.close()
        cleanup_groups(Path(config).parent)
    def close(self):self.stack.close()
    def call(self,name,args):
        client,original=self.calls[name]
        return client.call(original,args)


def cleanup_groups(directory):
    for path in Path(directory).glob('server-*.pid'):
        try:
            pid=int(path.read_text())
            if pid>1:os.killpg(pid,signal.SIGKILL)
        except (OSError,ValueError):pass
        path.unlink(missing_ok=True)

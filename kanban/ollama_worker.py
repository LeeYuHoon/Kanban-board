"""Ollama agent adapter. Fixed loopback endpoint; bounded, directory-fd file tools."""
import json
import os
from pathlib import Path
import sys
from http.client import HTTPConnection
from contextlib import contextmanager

LIMIT=1024*1024


def emit(value):
    print(json.dumps(value,ensure_ascii=False),flush=True)


class Files:
    def __init__(self,root,write):
        self.root=Path(root).resolve(strict=True)
        self.write=write

    @contextmanager
    def parent(self,name):
        if not isinstance(name,str) or not name or len(name)>1024 or '\x00' in name:
            raise ValueError('Invalid relative path')
        p=Path(name)
        if p.is_absolute() or any(x in ('.git','..') for x in p.parts):raise ValueError('Path outside workspace')
        fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            for part in p.parts[:-1]:
                child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                os.close(fd);fd=child
            yield fd,p.name
        finally:os.close(fd)

    def read(self,path):
        with self.parent(path) as (parent,name):
            fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
            with os.fdopen(fd,'rb') as stream:
                import stat
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):raise ValueError('Regular files only')
                data=stream.read(LIMIT+1)
                if len(data)>LIMIT:raise ValueError('File exceeds 1MB')
                return data.decode('utf-8')

    def call(self,name,args):
        if not isinstance(args,dict):raise ValueError('Tool arguments must be an object')
        if name=='list_files':
            paths=[]
            for root,dirs,files in os.walk(self.root,followlinks=False):
                dirs[:]=[d for d in dirs if d not in ('.git','node_modules','.venv','__pycache__') and not (Path(root)/d).is_symlink()]
                for f in files:
                    if not (Path(root)/f).is_symlink():paths.append(str((Path(root)/f).relative_to(self.root)))
                    if len(paths)>=2000:return {'files':paths,'more':True}
            return {'files':paths,'more':False}
        if name=='read_file':return self.read(args.get('path'))
        if not self.write:raise ValueError('Read-only mode')
        if name=='make_directory':
            with self.parent(args.get('path')) as (parent,base):os.mkdir(base,mode=0o700,dir_fd=parent)
            return 'created'
        if name=='write_file':
            content=args.get('content')
            if not isinstance(content,str) or len(content.encode())>LIMIT:raise ValueError('File exceeds 1MB')
            with self.parent(args.get('path')) as (parent,base):
                import secrets,stat
                try:
                    info=os.stat(base,dir_fd=parent,follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode):raise ValueError('Regular files only')
                    mode=stat.S_IMODE(info.st_mode)
                except FileNotFoundError:mode=0o600
                temporary='.kanban-write-'+secrets.token_hex(12)
                fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode,dir_fd=parent)
                try:
                    with os.fdopen(fd,'wb') as stream:stream.write(content.encode());stream.flush();os.fsync(stream.fileno())
                    os.rename(temporary,base,src_dir_fd=parent,dst_dir_fd=parent)
                finally:
                    try:os.unlink(temporary,dir_fd=parent)
                    except FileNotFoundError:pass
            return 'written'
        raise ValueError('Unknown tool')


def schemas(write):
    result=[]
    definitions=[('list_files','List relative project files',{}),('read_file','Read a UTF-8 project file',{'path':'string'})]
    if write:definitions += [('make_directory','Create a directory; parent must exist',{'path':'string'}),('write_file','Write a complete UTF-8 file; parent must exist',{'path':'string','content':'string'})]
    for name,desc,args in definitions:
        result.append({'type':'function','function':{'name':name,'description':desc,'parameters':{'type':'object','properties':{k:{'type':v} for k,v in args.items()},'required':list(args),'additionalProperties':False}}})
    return result


def request(path,body,port=11434):
    connection=HTTPConnection('127.0.0.1',port,timeout=120)
    try:
        connection.request('POST',path,json.dumps(body),{'Content-Type':'application/json'})
        response=connection.getresponse();raw=response.read(4*LIMIT+1)
        if len(raw)>4*LIMIT:raise ValueError('Ollama response too large')
        value=json.loads(raw)
        if response.status!=200:raise ValueError('Ollama 요청 실패: '+str(value.get('error','지원 모델·도구 설정을 확인하세요.'))[:400])
        return value
    finally:connection.close()


def run(model,effort,mode,*images):
    if not model or ':cloud' in model:raise ValueError('설치된 로컬 모델을 선택하세요.')
    metadata=request('/api/show',{'model':model})
    if metadata.get('remote_host') or metadata.get('remote_model'):raise ValueError('클라우드 Ollama 모델은 지원하지 않습니다.')
    tools=schemas(mode=='write');files=Files(Path.cwd(),mode=='write')
    prompt=sys.stdin.read(LIMIT+1)
    if len(prompt.encode('utf-8'))>LIMIT:raise ValueError('공통 규칙·도구·인계 본문이 1MiB를 넘었습니다. 내용을 줄인 뒤 다시 실행하세요.')
    if images and 'vision' not in (metadata.get('capabilities') or []):
        images=()
        prompt+='\n이 모델은 이미지를 볼 수 없어 첨부 이미지를 전달하지 않았습니다. 이미지가 필요한 판단은 확인하지 못했다고 쓰세요.\n'
        emit({'type':'item.completed','item':{'type':'command_output','text':'이 Ollama 모델은 이미지를 볼 수 없어 첨부 이미지를 전달하지 않았습니다.\n'}})
    from .tool_runtime import Session
    config_path=os.environ.get('KANBAN_MCP_CONFIG')
    config=json.loads(Path(config_path).read_text()) if config_path else {'servers':[]}
    session=Session(config['servers'],Path.cwd(),mode=='write')
    tools.extend(session.schemas)
    try:
        return agent_loop(model,effort,tools,files,prompt,session,images)
    finally:session.close()

def agent_loop(model,effort,tools,files,prompt,session,images=()):
    messages=[{'role':'user','content':prompt}]
    if images:
        import base64
        messages[0]['images']=[base64.b64encode(Path(image).read_bytes()).decode() for image in images]
    usage={'input_tokens':0,'output_tokens':0};usage_known=True
    emit({'type':'thread.started','thread_id':'ollama-local'})
    for step in range(30):
        body={'model':model,'messages':messages,'tools':tools,'stream':False,'keep_alive':'2m'}
        if effort!='default':body['think']={'on':True,'off':False}.get(effort,effort)
        value=request('/api/chat',body)
        counts=(value.get('prompt_eval_count'),value.get('eval_count'))
        if all(type(n) is int and n>=0 for n in counts):usage['input_tokens']+=counts[0];usage['output_tokens']+=counts[1]
        else:usage_known=False
        if value.get('done') is not True:raise ValueError('Ollama 완료 응답이 없습니다.')
        message=value.get('message')
        if not isinstance(message,dict):raise ValueError('Ollama 응답 형식 오류')
        messages.append(message)
        if message.get('content'):emit({'type':'item.completed','item':{'type':'agent_message','text':message['content']}})
        calls=message.get('tool_calls') or []
        if not calls:
            emit({'type':'turn.completed',**({'usage':usage} if usage_known else {})});return
        if len(calls)>20:raise ValueError('Too many tool calls')
        for call in calls:
            fn=call.get('function',{});name=fn.get('name');args=fn.get('arguments',{})
            try:result=session.call(name,args) if name in session.calls else files.call(name,args)
            except (OSError,ValueError,TimeoutError) as exc:result={'error':str(exc)[:400]}
            content=json.dumps(result,ensure_ascii=False)
            messages.append({'role':'tool','tool_name':name,'content':content})
            emit({'type':'item.completed','item':{'type':'tool_call','name':name,'path':args.get('path') if isinstance(args,dict) else None,'error':result.get('error') if isinstance(result,dict) else None}})
        if len(json.dumps([{k:v for k,v in m.items() if k!='images'} for m in messages]).encode())>4*LIMIT:raise ValueError('인계·도구 출력이 너무 큽니다. 작은 작업으로 나누세요.')
    raise ValueError('Ollama 도구 호출 30회 제한에 도달했습니다.')


if __name__=='__main__':
    try:run(*sys.argv[1:])
    except Exception as exc:
        emit({'type':'turn.failed','error':{'message':str(exc)[:500]}})
        sys.exit(1)

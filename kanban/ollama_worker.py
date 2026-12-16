"""Ollama agent adapter. Fixed loopback endpoint; bounded, directory-fd file tools."""
import json
import os
import re
import socket
from pathlib import Path
import sys
from http.client import HTTPConnection, HTTPException
from contextlib import contextmanager

LIMIT=1024*1024
# Ollama cuts a prompt that exceeds the context without an error, and what it drops first are the rules and the goal.
# So every request states its context, asks for a refusal instead of a cut, and grows the context when needed.
CONTEXT=16384   # smallest context requested
LARGEST=262144  # for a model that does not state its limit
RESERVE=8192    # room kept for the answer, thinking included
FIRST=1800      # seconds without any output: loading the model and reading a long prompt (a run ends after 30 minutes)
IDLE=300        # seconds between two pieces of an answer that has started


class TooLong(ValueError):
    """The prompt does not fit; `tokens` is the size Ollama counted, when it says so."""
    def __init__(self,text,tokens=None):super().__init__(text);self.tokens=tokens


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


def failure(value):
    text=str(value.get('error','지원 모델·도구 설정을 확인하세요.'))
    # Worded differently by the model runner and by Ollama itself.
    if re.search(r'(exceeds?|longer than) (the )?(available )?context',text):
        found=re.search(r'\((\d+) tokens\)',text)
        return TooLong('Ollama 요청 실패: '+text[:400],int(found.group(1)) if found else None)
    return ValueError('Ollama 요청 실패: '+text[:400])


def request(path,body,port=11434):
    """One answer. With `stream` the pieces are joined, so a slow model is waited for as long as it keeps writing."""
    stream=bool(body.get('stream'))
    connection=HTTPConnection('127.0.0.1',port,timeout=FIRST if stream else 120)
    try:
        connection.request('POST',path,json.dumps(body),{'Content-Type':'application/json'})
        sock=connection.sock
        response=connection.getresponse()
        if stream and response.status==200:return joined(response,sock)
        raw=response.read(4*LIMIT+1)
        if len(raw)>4*LIMIT:raise ValueError('Ollama response too large')
        value=json.loads(raw)
        if response.status!=200:raise failure(value)
        return value
    except socket.timeout:raise ValueError('Ollama 응답이 없어 중단했습니다. 모델 크기와 컴퓨터 상태를 확인한 뒤 다시 실행하세요.') from None
    except ConnectionRefusedError:raise ValueError('Ollama에 연결하지 못했습니다. Ollama를 실행한 뒤 다시 시도하세요.') from None
    except (ConnectionError,HTTPException):raise ValueError('Ollama 연결이 응답 도중 끊겼습니다. Ollama 상태를 확인한 뒤 다시 실행하세요.') from None
    finally:connection.close()


def joined(response,sock):
    text={'content':[],'thinking':[]};calls=[];size=0;role='assistant'
    while True:
        line=response.readline(4*LIMIT+1);size+=len(line)
        if size>64*LIMIT or len(line)>4*LIMIT:raise ValueError('Ollama response too large')
        if not line:raise ValueError('Ollama 완료 응답이 없습니다.')
        if not line.strip():continue
        value=json.loads(line)
        if value.get('error'):raise failure(value)
        sock.settimeout(IDLE)
        message=value.get('message')
        if message is not None and not isinstance(message,dict):raise ValueError('Ollama 응답 형식 오류')
        for key in text:
            if (message or {}).get(key):text[key].append(message[key])
        calls+=(message or {}).get('tool_calls') or [];role=(message or {}).get('role') or role
        if value.get('done') is True:break
    message={'role':role,'content':''.join(text['content'])}
    if text['thinking']:message['thinking']=''.join(text['thinking'])
    if calls:message['tool_calls']=calls
    return dict(value,message=message)


def estimate(text):
    """Tokens of a text, on the high side: code and Korean measure 3 to 4 bytes per token."""
    return len(text.encode('utf-8','replace'))//2


def context_length(metadata):
    values=[v for k,v in (metadata.get('model_info') or {}).items() if k.endswith('.context_length') and type(v) is int and v>0]
    return values[0] if values else None


class Context:
    """The context size of one run. It only grows: every change makes Ollama load the model again."""
    def __init__(self,maximum):self.maximum=maximum or LARGEST;self.size=min(CONTEXT,self.maximum);self.used=0
    def room(self):return max(0,self.maximum-self.used-min(RESERVE,self.maximum//4))
    def grow(self,tokens):
        """Make room for `tokens`; False when the model cannot take more than it already has."""
        before=self.size
        while self.size<min(tokens,self.maximum):self.size=min(self.size*2,self.maximum)
        return self.size>before
    def ask(self,body):
        """Returns the answer and the tokens of all attempts (None when Ollama did not count them)."""
        self.grow(self.used+RESERVE);spent=[0,0];cut=0
        while True:
            try:value=request('/api/chat',dict(body,options={'num_ctx':self.size},truncate=False,shift=False))
            except TooLong as exc:
                if exc.tokens:self.used=exc.tokens
                if self.grow((exc.tokens or self.size)+RESERVE):continue
                raise ValueError('입력이 이 모델이 읽을 수 있는 길이(%s토큰)를 넘었습니다. 작업을 나누거나 컨텍스트가 더 큰 모델을 선택하세요.'%format(self.size,',')) from None
            counts=(value.get('prompt_eval_count'),value.get('eval_count'))
            known=all(type(n) is int and n>=0 for n in counts)
            spent=[a+b for a,b in zip(spent,counts)] if known and spent else None
            if value.get('done_reason')=='length':
                # The answer ran into the end of the context. A cut answer is never passed on as a finished one.
                cut+=1
                if cut<3 and self.grow(self.size*2):continue
                raise ValueError('답변이 모델의 길이 한도(%s토큰)에서 끊겼습니다. 작업을 나누거나 컨텍스트가 더 큰 모델을 선택하세요.'%format(self.size,','))
            if known:self.used=sum(counts)
            return value,spent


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
        return agent_loop(model,effort,tools,files,prompt,session,images,context_length(metadata))
    finally:session.close()

def agent_loop(model,effort,tools,files,prompt,session,images=(),maximum=None):
    context=Context(maximum);context.used=estimate(prompt)+estimate(json.dumps(tools,ensure_ascii=False))+2000*len(images)
    messages=[{'role':'user','content':prompt}]
    if images:
        import base64
        messages[0]['images']=[base64.b64encode(Path(image).read_bytes()).decode() for image in images]
    usage={'input_tokens':0,'output_tokens':0};usage_known=True
    emit({'type':'thread.started','thread_id':'ollama-local'})
    for step in range(30):
        body={'model':model,'messages':messages,'tools':tools,'stream':True,'keep_alive':'2m'}
        if effort!='default':body['think']={'on':True,'off':False}.get(effort,effort)
        value,spent=context.ask(body)
        if spent:usage['input_tokens']+=spent[0];usage['output_tokens']+=spent[1]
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
            content=json.dumps(result,ensure_ascii=False);room=context.room()
            if estimate(content)>room:
                # Answering the model keeps the run alive; sending the file would end it.
                result={'error':'Result too large for the remaining context (about %d tokens, %d left). Read a smaller file.'%(estimate(content),room)}
                content=json.dumps(result)
            context.used+=estimate(content)
            messages.append({'role':'tool','tool_name':name,'content':content})
            emit({'type':'item.completed','item':{'type':'tool_call','name':name,'path':args.get('path') if isinstance(args,dict) else None,'error':result.get('error') if isinstance(result,dict) else None}})
        if len(json.dumps([{k:v for k,v in m.items() if k!='images'} for m in messages]).encode())>4*LIMIT:raise ValueError('인계·도구 출력이 너무 큽니다. 작은 작업으로 나누세요.')
    raise ValueError('Ollama 도구 호출 30회 제한에 도달했습니다.')


if __name__=='__main__':
    try:run(*sys.argv[1:])
    except Exception as exc:
        emit({'type':'turn.failed','error':{'message':str(exc)[:500]}})
        sys.exit(1)

"""Evidence scoped to an exact host/model/device/auth/permission combination."""
import json
import time
import uuid
from . import tool_registry as registry


def host_version(host):
    import re
    import subprocess
    from .model_transport import executable, MetadataError
    try:
        result=subprocess.run([executable(host),'--version'],stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=3)
        if result.returncode:return None
        match=re.search(r'\b\d+\.\d+(?:\.\d+)?(?:[-+][A-Za-z0-9.]+)?',result.stdout[:1000])
        return match.group(0) if match else None
    except (OSError,ValueError,MetadataError,subprocess.TimeoutExpired):return None


def combination(value):
    fields={'host','host_version','model','device','auth','permissions'}
    if not isinstance(value,dict) or set(value)!=fields: raise ValueError('호환성 확인 조합을 확인하세요.')
    if value['host'] not in registry.HOSTS or value['auth'] not in ('configured','missing','not-required'): raise ValueError('호스트·인증 상태를 확인하세요.')
    for key in ('host_version','model','device'):
        if not isinstance(value[key],str) or not 1<=len(value[key])<=160: raise ValueError('호환성 '+key+' 값을 확인하세요.')
    if not isinstance(value['permissions'],list) or any(not isinstance(v,str) or len(v)>160 for v in value['permissions']): raise ValueError('권한 목록을 확인하세요.')
    return json.dumps(dict(value,permissions=sorted(set(value['permissions']))),sort_keys=True)


def record(store,identifier,combo,stage,status,evidence,ttl=86400):
    key=combination(combo)
    if stage not in ('metadata','connection','task') or status not in ('passed','failed','unsupported','unverified'): raise ValueError('검증 단계를 확인하세요.')
    if not isinstance(evidence,str) or len(evidence)>16000: raise ValueError('검증 근거 크기를 확인하세요.')
    if not 1<=ttl<=86400*7: raise ValueError('검증 만료 시간을 확인하세요.')
    document=registry.release(store,identifier)
    if combo['host'] not in document['hosts']:status='unsupported';evidence='이 호스트를 지원하지 않는 도구입니다.'
    if not set(document['permissions'])<=set(combo['permissions']):status='unsupported';evidence='필요 권한이 허용되지 않았습니다.'
    if combo['auth']=='missing' and status!='unsupported':status='unverified';evidence='인증이 설정되지 않았습니다.'
    stamp=time.time();check=dict(id=uuid.uuid4().hex,release_id=identifier,combination=combo,stage=stage,status=status,evidence=evidence,checked_at=stamp,expires_at=stamp+ttl)
    with store.connect() as db:db.execute('INSERT INTO tool_checks VALUES (?,?,?,?,?,?,?,?)',(check['id'],identifier,key,stage,status,evidence,stamp,stamp+ttl))
    return check


def check_metadata(store,identifier,combo):
    document=registry.release(store,identifier);registry.verify(store,document)
    return record(store,identifier,combo,'metadata','passed','파일 해시·메타데이터 확인. 연결·대표 과제 실행은 아직 확인하지 않았습니다.')


def status(store,identifier,combo):
    key=combination(combo)
    with store.connect() as db:
        rows=db.execute('SELECT * FROM tool_checks WHERE release_id=? AND combination=? ORDER BY checked_at DESC,rowid DESC',(identifier,key)).fetchall()
    result={stage:dict(status='unverified',evidence='확인하지 않은 조합입니다.') for stage in ('metadata','connection','task')}
    seen=set()
    for row in rows:
        if row['stage'] in seen:continue
        seen.add(row['stage']);item=dict(row);item['combination']=combo
        if row['expires_at']<=time.time():item['status']='expired'
        result[row['stage']]=item
    return result


def probe(store,identifier,combo):
    """A connection probe proves transport only, never task quality or model compatibility."""
    import os
    from pathlib import Path
    import shutil
    import subprocess
    import signal
    import tempfile
    from .validation_worker import profile
    document=registry.release(store,identifier)
    metadata=check_metadata(store,identifier,combo)
    if metadata['status']!='passed':return record(store,identifier,combo,'connection',metadata['status'],metadata['evidence'])
    installed=host_version(combo['host'])
    if installed!=combo['host_version']:
        return record(store,identifier,combo,'connection','unverified','설치된 호스트 버전과 확인 조합이 다르거나 설치를 확인하지 못했습니다. 현재: '+str(installed or '미확인'))
    root=registry.verify(store,document)
    if document['kind']=='plugin':
        from .plugin_adapter import body
        body(root,document)
        return record(store,identifier,combo,'connection','passed','Pinned documentation plugin loaded; actual model compliance requires task evidence.')
    if document['kind']=='skill':
        text=(root/'SKILL.md').read_text()
        if len(text.encode())>256*1024:raise ValueError('스킬 본문이 너무 큽니다.')
        return record(store,identifier,combo,'connection','passed','고정된 SKILL.md를 UTF-8로 로드했습니다. 대표 과제·모델의 지시 준수는 미검증입니다.')
    if document['kind'] not in ('script','mcp'):return record(store,identifier,combo,'connection','unverified','이 종류의 실제 호스트 연결 어댑터는 아직 지원하지 않습니다.')
    args=document['entrypoint']
    if len(args)<2 or args[0] not in ('python3','node') or args[1] not in document['files']:
        raise ValueError('스크립트 연결 시험은 python3/node와 번들 안의 진입점 파일이 필요합니다.')
    executable=shutil.which(args[0]);sandbox=shutil.which('sandbox-exec')
    if not executable or not sandbox:return record(store,identifier,combo,'connection','unsupported','실행기 또는 macOS sandbox-exec가 없습니다.')
    with tempfile.TemporaryDirectory(prefix='tool-probe-') as temp:
        target=Path(temp)/'bundle';shutil.copytree(root,target)
        try:
            process=subprocess.Popen([sandbox,'-p',profile(target,Path(temp)),executable,*args[1:]],cwd=target,
                env={'PATH':os.environ.get('PATH','/usr/bin:/bin'),'HOME':temp,'TMPDIR':temp,'PYTHONDONTWRITEBYTECODE':'1'},
                stdin=subprocess.PIPE if document['kind']=='mcp' else subprocess.DEVNULL,
                stdout=subprocess.PIPE if document['kind']=='mcp' else subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
            details=None
            try:
                if document['kind']=='mcp':
                    from .mcp_probe import inspect
                    details=inspect(process);code=0
                else:code=process.wait(timeout=10)
            finally:
                try:os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                process.wait()
            status='passed' if code==0 else 'failed'
            evidence=('MCP stdio 초기화·도구 목록 확인: '+json.dumps(details,ensure_ascii=False)+'. 실제 호스트 연결·모델 도구 호출은 미검증입니다.') if details else '격리 복사본에서 진입점 종료 코드 '+str(code)+'. 네트워크 차단. 모델 대표 과제는 미검증입니다.'
        except (subprocess.TimeoutExpired,TimeoutError):status='failed';evidence='연결 시험이 10초를 넘었습니다.'
        except (ValueError,OSError) as exc:status='failed';evidence=str(exc)[:1000]
    return record(store,identifier,combo,'connection',status,evidence)


_versions={}


def overview(store):
    """Every registered release with its checks and the detected host versions.

    `checks` is the newest result per stage over all combinations (a quick summary only).
    `combinations` lists each host/model/permission combination with its own three stages;
    `ready` is true only when metadata, connection and task all passed and are unexpired
    within that one combination, and `current` when its host version is the installed one.
    Evidence from different combinations is never added together.
    """
    tools=registry.listing(store);stamp=time.time();latest={};grouped={}
    with store.connect() as db:
        for row in db.execute('SELECT release_id,combination,stage,status,evidence,checked_at,expires_at FROM tool_checks ORDER BY checked_at DESC,rowid DESC'):
            check=dict(status='expired' if row['expires_at']<=stamp else row['status'],evidence=row['evidence'],checked_at=row['checked_at'],expires_at=row['expires_at'])
            latest.setdefault((row['release_id'],row['stage']),dict(check,combination=json.loads(row['combination'])))
            grouped.setdefault(row['release_id'],{}).setdefault(row['combination'],{}).setdefault(row['stage'],check)
    hosts={}
    for host in registry.HOSTS:
        cached=_versions.get(host)
        if not cached or stamp-cached[0]>300:cached=_versions[host]=(stamp,host_version(host))
        hosts[host]=cached[1]
    missing=dict(status='unverified',evidence='아직 확인하지 않았습니다.')
    for tool in tools:
        tool['checks']={stage:latest.get((tool['id'],stage),dict(missing)) for stage in ('metadata','connection','task')}
        tool['combinations']=[]
        for key,stages in grouped.get(tool['id'],{}).items():
            combo=json.loads(key);checks={stage:stages.get(stage,dict(missing)) for stage in ('metadata','connection','task')}
            tool['combinations'].append(dict(combination=combo,checks=checks,
                ready=all(check['status']=='passed' for check in checks.values()),
                current=hosts.get(combo['host']) is not None and hosts[combo['host']]==combo['host_version']))
        tool['combinations'].sort(key=lambda item:max(check.get('checked_at',0) for check in item['checks'].values()),reverse=True)
        tool['ready_combinations']=[item['combination'] for item in tool['combinations'] if item['ready'] and item['current'] and item['combination']['auth']!='missing' and item['combination']['device']=='main']
    return dict(tools=tools,hosts=hosts)

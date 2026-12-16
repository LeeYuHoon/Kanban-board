"""Opt-in metadata discovery with leases, conditional GETs and bounded catch-up.
Never executes downloaded instructions or installs candidates.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
import uuid
from zoneinfo import ZoneInfo
from .collaboration import Conflict


def migrate(db):
    db.execute('''CREATE TABLE IF NOT EXISTS discovery_sources(id TEXT PRIMARY KEY,document TEXT NOT NULL,
        enabled INTEGER NOT NULL,next_run REAL NOT NULL,lease TEXT,lease_until REAL NOT NULL DEFAULT 0)''')
    db.execute('''CREATE TABLE IF NOT EXISTS discovery_candidates(source_id TEXT NOT NULL,release_key TEXT NOT NULL,
        document TEXT NOT NULL,first_seen REAL NOT NULL,last_seen REAL NOT NULL,PRIMARY KEY(source_id,release_key))''')


def next_run(source,stamp):
    local=datetime.fromtimestamp(stamp,ZoneInfo(source['timezone']))
    scheduled=local.replace(hour=source['hour'],minute=0,second=0,microsecond=0)
    if scheduled<=local:scheduled+=timedelta(days=1 if source['frequency']=='daily' else 7)
    return scheduled.timestamp()


def create(store,data):
    fields={'kind','target','frequency','timezone','hour','keywords','enabled'}
    if set(data)!=fields or data['kind'] not in ('github','mcp') or data['frequency'] not in ('daily','weekly'):raise ValueError('탐색 출처와 주기를 확인하세요.')
    if type(data['enabled']) is not bool or type(data['hour']) is not int or not 0<=data['hour']<=23:raise ValueError('탐색 시간·활성 상태를 확인하세요.')
    try:ZoneInfo(data['timezone'])
    except (KeyError,TypeError):raise ValueError('시간대를 확인하세요.') from None
    if not isinstance(data['target'],str) or len(data['target'])>160:raise ValueError('탐색 대상을 확인하세요.')
    if data['kind']=='github' and not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',data['target']):raise ValueError('GitHub 출처는 owner/repository 형식입니다.')
    if not isinstance(data['keywords'],list) or len(data['keywords'])>20 or any(not isinstance(k,str) or not 1<=len(k)<=80 for k in data['keywords']):raise ValueError('프로젝트 필요 기능 키워드를 확인하세요.')
    stamp=time.time();document=dict(data,id=uuid.uuid4().hex,status='scheduled' if data['enabled'] else 'paused',cursor=None,etag=None,last_url=None,last_success=None,watermark=None,error=None,requests=0,model_budget=0)
    with store.connect() as db:
        db.execute('INSERT INTO discovery_sources(id,document,enabled,next_run) VALUES (?,?,?,?)',(document['id'],json.dumps(document,ensure_ascii=False),int(data['enabled']),next_run(document,stamp)))
    return get(store,document['id'])


def get(store,identifier):
    with store.connect() as db:row=db.execute('SELECT * FROM discovery_sources WHERE id=?',(identifier,)).fetchone()
    if not row:raise ValueError('탐색 일정을 찾을 수 없습니다.')
    return dict(json.loads(row['document']),enabled=bool(row['enabled']),next_run=row['next_run'],running=row['lease_until']>time.time())


def listing(store):
    with store.connect() as db:
        identifiers=[row[0] for row in db.execute('SELECT id FROM discovery_sources ORDER BY rowid DESC')]
        candidates=[json.loads(row[0]) for row in db.execute('SELECT document FROM discovery_candidates ORDER BY last_seen DESC LIMIT 200')]
    return dict(sources=[get(store,i) for i in identifiers],candidates=candidates)


def enable(store,identifier,value):
    if type(value) is not bool:raise ValueError('활성 상태를 확인하세요.')
    source=get(store,identifier)
    source['status']='scheduled' if value else 'paused'
    with store.connect() as db:
        # Revoking the lease prevents an in-flight response from restoring a paused schedule.
        db.execute('UPDATE discovery_sources SET enabled=?,document=?,lease=NULL,lease_until=0,next_run=? WHERE id=?',(int(value),json.dumps(source,ensure_ascii=False),next_run(source,time.time()),identifier))
    return get(store,identifier)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError('탐색 출처의 리디렉션은 자동으로 따라가지 않습니다.')


def fetch(source):
    params={}
    if source['kind']=='github':
        page=int(source.get('cursor') or 1)
        if not 1<=page<=5:raise ValueError('GitHub 페이지 범위를 확인하세요.')
        url='https://api.github.com/repos/'+source['target']+'/releases?per_page=20&page='+str(page)
    else:
        params={'limit':100,'version':'latest'}
        if source['target']:params['search']=source['target']
        if source.get('cursor'):params['cursor']=source['cursor']
        elif source.get('watermark'):params['updated_since']=source['watermark']
        url='https://registry.modelcontextprotocol.io/v0.1/servers?'+urlencode(params)
    headers={'Accept':'application/json','User-Agent':'Kanban-Workspace-Discovery/1'}
    if source.get('etag') and source.get('last_url')==url:headers['If-None-Match']=source['etag']
    try:
        with build_opener(NoRedirect).open(Request(url,headers=headers),timeout=8) as response:
            body=response.read(2*1024*1024+1)
            if len(body)>2*1024*1024:raise ValueError('출처 응답이 2MiB를 넘었습니다.')
            next_cursor=str(page+1) if source['kind']=='github' and page<5 and 'rel="next"' in response.headers.get('Link','') else None
            return dict(status=200,data=json.loads(body),etag=response.headers.get('ETag'),url=url,next_cursor=next_cursor)
    except HTTPError as exc:
        if exc.code==304:return dict(status=304,url=url,etag=source.get('etag'))
        if exc.code in (403,429):
            retry=exc.headers.get('Retry-After','900')
            try:delay=max(60,min(86400,int(retry)))
            except ValueError:delay=900
            reset=exc.headers.get('X-RateLimit-Reset')
            if reset and reset.isdigit():delay=max(delay,min(86400,max(60,int(reset)-int(time.time()))))
            return dict(status=429,retry=delay,url=url)
        raise ValueError('출처 HTTP 오류 '+str(exc.code)) from None


def releases(source,data):
    if source['kind']=='github':
        if not isinstance(data,list):raise ValueError('GitHub 릴리스 목록 형식 오류')
        entries=[dict(name=source['target'],version=item.get('tag_name'),description=item.get('body') or '',url=item.get('html_url'),status='prerelease' if item.get('prerelease') else 'released') for item in data[:100] if isinstance(item,dict) and not item.get('draft')]
        cursor=None
    else:
        if not isinstance(data,dict) or not isinstance(data.get('servers'),list):raise ValueError('MCP Registry 목록 형식 오류')
        entries=[]
        for item in data['servers'][:100]:
            if not isinstance(item,dict) or not isinstance(item.get('server'),dict):raise ValueError('MCP 서버 메타데이터 형식 오류')
            server=item['server']
            if not isinstance(server.get('repository') or {},dict) or not isinstance(item.get('_meta',{}),dict):raise ValueError('MCP 출처 메타데이터 형식 오류')
            official=item.get('_meta',{}).get('io.modelcontextprotocol.registry/official') or {}
            if not isinstance(official,dict):raise ValueError('MCP 상태 메타데이터 형식 오류')
            entries.append(dict(name=server.get('name'),version=server.get('version'),description=server.get('description') or '',url=(server.get('repository') or {}).get('url'),status=official.get('status','unverified')))
        if not isinstance(data.get('metadata',{}),dict):raise ValueError('MCP 페이지 메타데이터 형식 오류')
        cursor=data.get('metadata',{}).get('nextCursor')
        if cursor is not None and (not isinstance(cursor,str) or len(cursor)>2000):raise ValueError('MCP 목록 커서를 확인하세요.')
    result=[]
    for entry in entries:
        if not isinstance(entry['name'],str) or not isinstance(entry['version'],str) or not entry['version']:continue
        entry['description']=str(entry['description'])[:6000]
        matches=[k for k in source['keywords'] if k.lower() in (entry['name']+' '+entry['description']).lower()]
        entry.update(source_id=source['id'],reason='프로젝트 필요 키워드: '+', '.join(matches) if matches else '사용자가 지정한 출처의 릴리스 변화',matched_keywords=matches,verified=False)
        result.append(entry)
    return result,cursor


def run(store,identifier,manual=False,fetcher=None):
    fetcher=fetcher or fetch
    stamp=time.time();lease=uuid.uuid4().hex
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT * FROM discovery_sources WHERE id=?',(identifier,)).fetchone()
        if not row:raise ValueError('탐색 출처가 없습니다.')
        if row['lease_until']>stamp:raise Conflict('이미 탐색 중입니다.')
        if not manual and (not row['enabled'] or row['next_run']>stamp):return get(store,identifier)
        source=json.loads(row['document']);source['enabled']=bool(row['enabled'])
        if not source.get('cursor'):source['scan_started']=stamp
        db.execute('UPDATE discovery_sources SET lease=?,lease_until=? WHERE id=?',(lease,stamp+60,identifier))
    entries=[];next_stamp=next_run(source,stamp)
    try:
        response=fetcher(source);source['requests']=source.get('requests',0)+1
        if response['status']==429:source.update(status='rate_limited',error='출처 요청 한도에 도달했습니다.');next_stamp=stamp+response['retry']
        else:
            if response['status']==200:
                entries,cursor=releases(source,response['data'])
                if source['kind']=='github':cursor=response.get('next_cursor')
                if cursor and cursor==source.get('cursor'):raise ValueError('출처 목록 커서가 반복됩니다.')
                source['cursor']=cursor
                if cursor:next_stamp=stamp+60
                else:source['watermark']=datetime.fromtimestamp(source.get('scan_started',stamp),timezone.utc).isoformat()
            elif response['status']!=304:raise ValueError('출처 응답 상태 오류')
            source.update(etag=response.get('etag'),last_url=response.get('url'),last_success=stamp,status='scheduled' if source['enabled'] else 'paused',error=None)
    except (ValueError,OSError,TypeError,KeyError) as exc:
        source.update(status='retry_wait',error=str(exc)[:500]);next_stamp=stamp+900
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current=db.execute('SELECT lease FROM discovery_sources WHERE id=?',(identifier,)).fetchone()
        if not current or current[0]!=lease:return get(store,identifier)
        for entry in entries:
            key=hashlib.sha256((entry['name']+'\0'+entry['version']).encode()).hexdigest()
            db.execute('INSERT INTO discovery_candidates VALUES (?,?,?,?,?) ON CONFLICT(source_id,release_key) DO UPDATE SET document=excluded.document,last_seen=excluded.last_seen',(identifier,key,json.dumps(entry,ensure_ascii=False),stamp,stamp))
        db.execute('UPDATE discovery_sources SET document=?,next_run=?,lease=NULL,lease_until=0 WHERE id=?',(json.dumps(source,ensure_ascii=False),next_stamp,identifier))
    return get(store,identifier)


class Scheduler:
    def __init__(self,store):self.store=store;self.stop_event=threading.Event();self.thread=threading.Thread(target=self.loop,daemon=True)
    def start(self):self.thread.start()
    def stop(self):self.stop_event.set();self.thread.join(timeout=10)
    def loop(self):
        from .polling import guarded
        while not self.stop_event.is_set():
            guarded('discovery',self.poll)
            self.stop_event.wait(30)
    def poll(self):
            with self.store.connect() as db:identifiers=[r[0] for r in db.execute('SELECT id FROM discovery_sources WHERE enabled=1 AND next_run<=? AND lease_until<=? LIMIT 4',(time.time(),time.time()))]
            for identifier in identifiers:
                if self.stop_event.is_set():break
                try:
                    run(self.store,identifier)
                    if not self.stop_event.is_set():
                        from .candidate_assessment import scheduled
                        scheduled(self.store,identifier)
                except (ValueError,Conflict):pass

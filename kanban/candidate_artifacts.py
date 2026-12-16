"""Download a discovered GitHub tag into a bounded review-only staging directory."""
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
from urllib.parse import quote
from urllib.request import Request, build_opener
import zipfile
from .discovery import NoRedirect
from . import tool_registry

MAX_ARCHIVE=10*1024*1024


def download(url):
    with build_opener(NoRedirect).open(Request(url,headers={'User-Agent':'Kanban-Candidate-Review/1'}),timeout=15) as response:
        body=response.read(MAX_ARCHIVE+1)
    if len(body)>MAX_ARCHIVE:raise ValueError('후보 압축 파일은 10MiB 이하로 나누세요.')
    return body


def stage(store,data,fetcher=None):
    if set(data)!={'source_id','name','version'} or any(not isinstance(v,str) or not 1<=len(v)<=500 for v in data.values()):raise ValueError('발견한 후보의 출처·이름·버전을 선택하세요.')
    key=hashlib.sha256((data['name']+'\0'+data['version']).encode()).hexdigest()
    with store.connect() as db:
        source=db.execute('SELECT document FROM discovery_sources WHERE id=?',(data['source_id'],)).fetchone()
        candidate=db.execute('SELECT document FROM discovery_candidates WHERE source_id=? AND release_key=?',(data['source_id'],key)).fetchone()
    if not source or not candidate:raise ValueError('먼저 지정 출처에서 후보를 탐색하세요.')
    source=json.loads(source[0])
    if source['kind']!='github' or source['target']!=data['name']:raise ValueError('GitHub 릴리스 소스만 로컬 검토용으로 내려받을 수 있습니다. MCP는 별도 설치 메타데이터를 검토하세요.')
    # Never follow a candidate-provided URL or executable installation instruction.
    url='https://codeload.github.com/'+source['target']+'/zip/refs/tags/'+quote(data['version'],safe='')
    archive=(fetcher or download)(url)
    if not isinstance(archive,bytes) or len(archive)>MAX_ARCHIVE:raise ValueError('후보 압축 파일 크기 오류')
    archive_hash=hashlib.sha256(archive).hexdigest()
    parent=store.path.resolve().parent/'candidate-staging';parent.mkdir(parents=True,exist_ok=True)
    destination=parent/archive_hash
    with tempfile.TemporaryDirectory(prefix='candidate-',dir=parent) as temp:
        root=Path(temp)/'bundle';root.mkdir();count=0;total=0;seen=set();prefix=None
        try:
            with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
                if len(bundle.infolist())>1000:raise ValueError('후보 압축 항목 수가 1000개를 넘었습니다.')
                for item in bundle.infolist():
                    path=PurePosixPath(item.filename)
                    if path.is_absolute() or '..' in path.parts or '\\' in item.filename or not path.parts:raise ValueError('후보에 유효하지 않은 경로가 있습니다.')
                    if prefix is None:prefix=path.parts[0]
                    if path.parts[0]!=prefix:raise ValueError('후보 압축 루트가 여러 개입니다.')
                    relative=PurePosixPath(*path.parts[1:])
                    if stat.S_ISLNK(item.external_attr>>16):raise ValueError('후보 심볼릭 링크는 지원하지 않습니다.')
                    if item.is_dir():continue
                    if str(relative)=='.' or relative in seen:raise ValueError('후보 파일 경로가 중복되거나 비어 있습니다.')
                    seen.add(relative);count+=1;total+=item.file_size
                    if count>200 or total>4*1024*1024:raise ValueError('후보는 200파일·4MiB 이하로 준비하세요.')
                    with bundle.open(item) as stream:content=stream.read(4*1024*1024+1)
                    if len(content)!=item.file_size or len(content)>4*1024*1024:raise ValueError('후보 파일 크기가 선언과 다릅니다.')
                    target=root/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content)
        except zipfile.BadZipFile:raise ValueError('유효한 ZIP 후보가 아닙니다.') from None
        files=tool_registry.collect(root)
        manifest={name:hashlib.sha256(body).hexdigest() for name,body in files.items()}
        # Staging is content-addressed; registration separately copies and rehashes.
        if not destination.exists():shutil.copytree(root,destination)
        elif tool_registry.collect(destination)!=files:raise ValueError('기존 후보 검토본이 변경되었습니다. 다시 등록하기 전에 확인하세요.')
    licenses=[name for name in files if PurePosixPath(name).name.lower().startswith(('license','copying'))]
    return dict(directory=str(destination),source=url,archive_sha256=archive_hash,files=manifest,license_files=licenses,skill_preview=files.get('SKILL.md',b'').decode('utf-8','replace')[:12000],installed=False,verified=False,message='검토용 파일만 저장했습니다. 라이선스·권한·설치 스크립트를 검토한 뒤 도구함에서 고정 버전으로 등록하세요.')

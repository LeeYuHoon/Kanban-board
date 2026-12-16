"""Bounded, non-destructive Markdown rule discovery. Never follows outside references."""
import hashlib
import os
import stat
from pathlib import Path, PurePosixPath
import re
from urllib.parse import unquote, urlsplit

MAX_FILES = 64
MAX_BYTES = 256 * 1024
ROOTS = ('commons.md', 'AGENTS.md', 'CLAUDE.md', '.claude/CLAUDE.md', '.codex/AGENTS.md')
SECRET = re.compile(r'(^|[/_.-])(env|secret|secrets|credential|credentials|token|tokens|private|id_rsa|id_ed25519)([/_.-]|$)', re.I)
LINK = re.compile(r'\[[^\]]*\]\(([^\s)#]+)(?:#[^\s)]*)?\)|(?<!\w)@((?:\.?\.?/)?[\w./-]+\.md)')


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def discover(root):
    root = Path(root).resolve(strict=True)
    sources, issues, edges, seen, stack = [], [], [], set(), set()
    total = 0

    def issue(kind, path, message):
        issues.append(dict(kind=kind, path=path, message=message))

    def visit(name, required=False):
        nonlocal total
        path = root / name
        relative = str(PurePosixPath(name))
        if SECRET.search(relative) or path.suffix.lower() != '.md':
            issue('excluded', relative, '시크릿 또는 Markdown 이외 파일은 읽지 않습니다.')
            return
        try:
            resolved = path.resolve(strict=True)
            relative = resolved.relative_to(root).as_posix()
        except FileNotFoundError:
            if required: issue('missing', relative, '참조 문서가 없습니다.')
            return
        except (ValueError, RuntimeError, OSError):
            issue('outside', relative, '프로젝트 밖 또는 유효하지 않은 참조입니다.')
            return
        if SECRET.search(relative) or resolved.suffix.lower() != '.md':
            issue('excluded', relative, '시크릿 참조를 제외했습니다.')
            return
        # Do not allow a safe-looking link to read a secret or a mutable symlink target.
        if any(p.is_symlink() for p in [path, *path.parents] if p != root and root in p.parents):
            issue('symlink', relative, '심볼릭 링크 문서는 가져오지 않습니다.')
            return
        if relative in stack:
            issue('cycle', relative, '규칙 참조가 순환합니다.')
            return
        if relative in seen: return
        if len(seen) >= MAX_FILES:
            issue('limit', relative, '가져오기 한도(64파일·256KiB)를 넘었습니다.')
            return
        seen.add(relative)
        # Bound the read itself; a file can grow after discovery. Nonblocking open
        # also prevents a named pipe masquerading as Markdown from hanging HTTP.
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(fd, 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    issue('encoding', relative, '일반 Markdown 파일만 가져올 수 있습니다.')
                    return
                raw = stream.read(MAX_BYTES - total + 1)
        except (OSError, ValueError):
            issue('encoding', relative, '문서를 읽을 수 없습니다. 파일 종류와 읽기 권한을 확인하세요.')
            return
        if len(raw) + total > MAX_BYTES:
            issue('limit', relative, '가져오는 중 파일 크기가 한도를 넘었습니다.')
            return
        total += len(raw)
        try: content = raw.decode('utf-8')
        except UnicodeError:
            issue('encoding', relative, 'UTF-8 문서만 지원합니다.')
            return
        sources.append(dict(path=relative, sha256=digest(content), content=content))
        stack.add(relative)
        for match in LINK.finditer(content):
            if len(edges)>=256:
                issue('limit',relative,'규칙 참조 256개 한도를 넘었습니다.');break
            target = match.group(1) or match.group(2)
            try:
                parts = urlsplit(target)
            except ValueError:
                issue('outside', target, '유효하지 않은 문서 참조입니다.')
                continue
            if parts.scheme or parts.netloc or not parts.path: continue
            target = unquote(parts.path)
            next_path = str(PurePosixPath(relative).parent / target)
            edges.append(dict(source=relative, target=next_path))
            visit(next_path, True)
        stack.remove(relative)

    for name in ROOTS: visit(name)
    bodies = {}
    for source in sources:
        previous = bodies.get(source['sha256'])
        if previous: issue('duplicate', source['path'], '같은 본문: ' + previous)
        bodies[source['sha256']] = source['path']
    # Semantic differences require a human decision; do not pretend a text heuristic proves equivalence.
    variants = {s['sha256'] for s in sources if Path(s['path']).name in ('AGENTS.md', 'CLAUDE.md')}
    if len(variants) > 1:
        issue('conflict', 'AGENTS.md / CLAUDE.md', '호스트별 규칙 본문이 다릅니다. 통합 초안을 검토하세요.')
    unique = list({s['sha256']: s for s in reversed(sources)}.values())
    body = '\n\n'.join('## 원본: '+s['path']+'\n\n'+s['content'].strip() for s in reversed(unique))
    return dict(sources=sources, edges=edges, issues=issues, body=body, sha256=digest(body))

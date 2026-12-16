"""Images the user pastes into any text the AI reads.

A pasted image is part of the text: the field holds a mark such as [이미지 0123456789abcdef], named after the
image's content. Goals, plans, answers, change requests and research questions already travel to every stage,
child task and computer as text, so the mark travels with them. Only where a prompt is handed to an AI are the
marks resolved: each run gets copies of the images its prompt names, and no access to the others.
"""
import base64
import binascii
import hashlib
import os
import re
import shutil
import uuid

MARK = re.compile(r'\[이미지 ([0-9a-f]{16})\]')
NAME = re.compile(r'[0-9a-f]{16}')
TYPES = dict(png='image/png', jpg='image/jpeg', gif='image/gif', webp='image/webp')
MAX_BYTES = 10 * 1024 * 1024
MAX_REQUEST = MAX_BYTES * 4 // 3 + 8192   # one image as base64 in JSON
MAX_IMAGES = 10   # handed over with one prompt


def folder(store):
    return store.path.resolve().parent / 'attachments'


def names(text):
    return list(dict.fromkeys(MARK.findall(text)))


def plain(text):
    """For summaries and report files, where the mark's number means nothing to a reader."""
    return MARK.sub('[이미지]', text)


def kind(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp'
    raise ValueError('PNG·JPEG·GIF·WebP 이미지만 첨부할 수 있습니다.')


def save(store, request):
    if set(request) != {'data'} or not isinstance(request['data'], str):
        raise ValueError('이미지 첨부 요청이 올바르지 않습니다.')
    try:
        data = base64.b64decode(request['data'], validate=True)
    except (binascii.Error, ValueError):
        raise ValueError('이미지 첨부 요청이 올바르지 않습니다.') from None
    if len(data) > MAX_BYTES:
        raise ValueError('이미지는 한 장에 10MB까지 첨부할 수 있습니다.')
    suffix, name = kind(data), hashlib.sha256(data).hexdigest()[:16]
    target = folder(store)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not find(store, name):
        part = target / (uuid.uuid4().hex + '.part')
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as stream:
            stream.write(data)
        os.replace(part, target / (name + '.' + suffix))
    return dict(name=name)


def find(store, name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        return None
    return next((path for path in (folder(store) / (name + '.' + suffix) for suffix in TYPES) if path.is_file()), None)


def load(store, name):
    found = find(store, name)
    if not found:
        raise ValueError('첨부 이미지를 찾을 수 없습니다.')
    return found.read_bytes(), TYPES[found.suffix[1:]]


def deliver(store, text, target, earlier=''):
    """(copied files, prompt addition, message for the user) for a prompt; `earlier` is the instruction it continues."""
    wanted = names(text + '\n' + earlier)
    if not wanted:
        return [], '', ''
    copies, lines, missing = [], [], 0
    for name in wanted[:MAX_IMAGES]:
        source = find(store, name)
        if not source:
            missing += 1
            continue
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
        copy = target / source.name
        shutil.copyfile(source, copy)
        copies.append(str(copy))
        lines.append('- [이미지 %s]%s: %s' % (name, '' if name in names(text) else ' (이전 지시에 첨부)', copy))
    left = missing + max(0, len(wanted) - MAX_IMAGES)
    note = ''
    if lines:
        note += '\n\n사용자가 첨부한 이미지입니다. 위 글의 [이미지 …] 표시가 가리키는 파일입니다.\n' + '\n'.join(lines) + '\n답하기 전에 이미지를 직접 보세요. 볼 수 없으면 본 것처럼 쓰지 말고 그렇다고 알리세요.\n'
    if left:
        note += '\n[이미지 …] 표시 중 %d개는 전달하지 못했습니다. 그 내용을 추측하지 말고 확인하지 못했다고 알리세요.\n' % left
    problem = '첨부 이미지 %d개를 전달하지 못했습니다. (파일 없음 %d개, 한 번에 %d개까지 전달)\n' % (left, missing, MAX_IMAGES) if left else ''
    return copies, note, problem


def equip(store, tool, args, text, workspace):
    """A research call with its images: they lie in its own folder, which Claude may read; Codex takes them as arguments."""
    copies, note, _ = deliver(store, text, workspace / 'attached-images')
    if copies and tool == 'codex':
        args = args[:-1] + ['--image=' + ','.join(copies)] + args[-1:]
    return args, text + note

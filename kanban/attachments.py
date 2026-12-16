"""Images the user pastes into a task's chat, kept beside the database and handed to the AI of that run.

A file is named after its content, so sending the same image again stores nothing new. Each task has its own
folder: an AI that may read the images of one task cannot read those of another.
"""
import base64
import binascii
import hashlib
import os
import re
import uuid

from . import collaboration

NAME = re.compile(r'[0-9a-f]{32}\.(png|jpg|gif|webp)')
TYPES = dict(png='image/png', jpg='image/jpeg', gif='image/gif', webp='image/webp')
MAX_BYTES = 10 * 1024 * 1024
MAX_REQUEST = MAX_BYTES * 4 // 3 + 4096   # the same image as base64 in JSON
MAX_IMAGES = 5


def folder(store, task_id):
    return store.path.resolve().parent / 'attachments' / collaboration.identifier(task_id)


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
    if set(request) != {'task_id', 'data'} or not isinstance(request['data'], str):
        raise ValueError('이미지 첨부 요청이 올바르지 않습니다.')
    if collaboration.detail(store, request['task_id'])['archived']:
        raise ValueError('보관한 작업에는 첨부할 수 없습니다.')
    try:
        data = base64.b64decode(request['data'], validate=True)
    except (binascii.Error, ValueError):
        raise ValueError('이미지 첨부 요청이 올바르지 않습니다.') from None
    if len(data) > MAX_BYTES:
        raise ValueError('이미지는 한 장에 10MB까지 첨부할 수 있습니다.')
    name = hashlib.sha256(data).hexdigest()[:32] + '.' + kind(data)
    target = folder(store, request['task_id'])
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not (target / name).is_file():
        part = target / (uuid.uuid4().hex + '.part')
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as stream:
            stream.write(data)
        os.replace(part, target / name)
    return dict(name=name)


def path(store, task_id, name):
    if not isinstance(name, str) or not NAME.fullmatch(name) or not (folder(store, task_id) / name).is_file():
        raise ValueError('첨부 이미지를 찾을 수 없습니다.')
    return folder(store, task_id) / name


def load(store, task_id, name):
    found = path(store, task_id, name)
    return found.read_bytes(), TYPES[found.suffix[1:]]


def check(store, task_id, names, tool):
    """The attachment list of a run that is about to start."""
    if not isinstance(names, list) or not 1 <= len(names) <= MAX_IMAGES:
        raise ValueError('이미지는 한 번에 %d장까지 첨부할 수 있습니다.' % MAX_IMAGES)
    if tool not in ('claude', 'codex'):
        raise ValueError('이미지는 Claude Code나 Codex에 보낼 수 있습니다. 실행 AI를 바꾸거나 이미지를 빼세요.')
    for name in names:
        path(store, task_id, name)
    return list(dict.fromkeys(names))


def handoff(store, run, parent):
    """(paths, prompt text) for a direct run: its own images, then those of the run it continues."""
    if run.get('flow_id') or run['tool'] not in ('claude', 'codex'):
        return [], ''
    own = run['attachments']
    earlier = [name for name in (parent or {}).get('attachments', []) if name not in own]
    paths, text = [], ''
    for names, title in ((own, '이번 지시에 사용자가 첨부한 이미지'), (earlier, '이전 실행에 사용자가 첨부했던 이미지')):
        found = [str(folder(store, run['task_id']) / name) for name in names if (folder(store, run['task_id']) / name).is_file()]
        if found:
            paths += found
            text += '\n\n' + title + ' (순서대로):\n' + '\n'.join('%d. %s' % item for item in enumerate(found, 1))
    if text:
        text += '\n답하기 전에 이미지를 직접 열어 보세요. 볼 수 없으면 본 것처럼 쓰지 말고 그렇다고 알리세요.\n'
    return paths, text

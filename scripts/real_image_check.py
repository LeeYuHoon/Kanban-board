"""Do real Claude and Codex see a pasted image: in a chat instruction, in the run that continues it, in a task's goal,
and in a research question that continues an earlier conversation?

The image is a random five-digit number that is written nowhere else, so naming it proves the image was read.
Temporary project only. Consumes a small amount of quota.

    python3 scripts/real_image_check.py [claude] [codex]
"""
import base64
from pathlib import Path
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import uuid
import zlib
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kanban import attachments, collaboration as c, executions as runs, research  # noqa: E402
from kanban.store import Store  # noqa: E402
from kanban.workspace_artifacts import answers  # noqa: E402

DIGITS = ('01110100011001110101110011000101110', '00100011000010000100001000010001110', '01110100010000100010001000100011111',
          '11111000100010000010000011000101110', '00010001100101010010111110001000010', '11111100001111000001000011000101110',
          '00110010001000011110100011000101110', '11111000010001000100010000100001000', '01110100011000101110100011000101110',
          '01110100011000101111000010001001100')


def picture(number, scale=12):
    rows = []
    for y in range(9):
        row = ''.join('0' + (DIGITS[int(d)][(y - 1) * 5:(y - 1) * 5 + 5] if 0 < y < 8 else '00000') for d in number) + '0'
        rows += [b'\0' + b''.join((b'\x10' if bit == '1' else b'\xff') * scale for bit in row)] * scale
    width = (len(rows[0]) - 1)

    def chunk(name, data):
        return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, len(rows), 8, 0, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b''.join(rows))) + chunk(b'IEND', b''))


class Catalog:
    def snapshot(self):
        return {'tools': {name: {'models': [{'value': '', 'efforts': ['default', 'low']}]} for name in ('claude', 'codex')}}


def main():
    failed = False
    for tool in [name for name in sys.argv[1:] if name in ('claude', 'codex')] or ['claude', 'codex']:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            project = root / 'project'
            project.mkdir()
            (project / 'README.md').write_text('QA\n')
            for args in (('init',), ('config', 'user.name', 'QA'), ('config', 'user.email', 'qa@example.invalid'), ('add', '.'), ('commit', '-m', 'fixture')):
                runs.git(project, *args)
            store = Store(root / 'state' / 'qa.sqlite3')
            board = store.create_board('QA', str(project))
            assigned = dict(tool=tool, model='', effort='low')
            manager = runs.Manager(store, Catalog())

            def pasted(number):
                return '[이미지 %s]' % attachments.save(store, dict(data=base64.b64encode(picture(number)).decode()))['name']

            def task(goal):
                return c.create(store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='QA', goal=goal, roles={role: assigned for role in c.ROLES}))

            def ask(item, question, parent=None):
                run = manager.start(item['id'], dict(id=uuid.uuid4().hex, role='plan', revision=item['revision'], mode='read-only', instruction=question, **(dict(parent=parent) if parent else {})))
                started = time.monotonic()
                while run['status'] in runs.ACTIVE and time.monotonic() - started < 300:
                    time.sleep(1)
                    run = runs.detail(store, run['id'])
                return run, answers(store, run['id']).strip() if run['status'] == 'succeeded' else run['error'] or run['status']

            def report(label, good, text):
                nonlocal failed
                failed |= not good
                print('%s %s · %s · %s' % ('pass' if good else 'FAIL', tool, label, text[-160:].replace('\n', ' ')), flush=True)
            try:
                first, second = [''.join(random.choice('0123456789') for _ in range(5)) for _ in range(2)]
                chat = task('사용자의 질문에 답한다.')
                run, text = ask(chat, pasted(first) + ' 이 이미지에 무엇이 있는지 한 문장으로 설명하세요. 숫자는 답에 적지 마세요.')
                report('대화', run['status'] == 'succeeded', text)
                run, text = ask(chat, '앞에서 첨부한 이미지에 적힌 다섯 자리 숫자만 답하세요.', run['id'])
                report('이어받기', first in text, text)
                run, text = ask(task('이 그림에 적힌 숫자를 확인한다: ' + pasted(second)), '목표의 그림에 적힌 다섯 자리 숫자만 답하세요.')
                report('작업 목표', second in text, text)
                # The research commands without web search: a first question, then one that resumes the conversation.
                folder, session = root / 'research', None
                for number, label in ((first, '리서치'), (second, '리서치 후속')):
                    folder.mkdir(exist_ok=True)
                    args, prompt = attachments.equip(store, tool, research.command(tool, '', 'low', session, False), pasted(number) + ' 이 이미지에 적힌 다섯 자리 숫자만 답하세요.', folder)
                    done = subprocess.run(args, input=prompt, cwd=folder, capture_output=True, text=True, timeout=300)
                    parsed = research.parse_output(tool, done.stdout.splitlines())
                    session = parsed.get('session')
                    shutil.rmtree(folder)
                    report(label, number in parsed['report'] and bool(session), parsed['report'] or done.stderr)
            finally:
                manager.stop()
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())

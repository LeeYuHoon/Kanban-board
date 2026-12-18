"""A task's record as a report: Markdown first, plus an HTML reading copy and a decision-question form.

Built only from what is already stored (task, automatic flow, runs); no model is called.
"""
import json
import re
from datetime import datetime
from pathlib import Path

from . import attachments, collaboration as c, executions as runs, report_html, workflows
from .git_setup import REPORT_FOLDERS
from .parallel_reviews import notes
from .workspace_artifacts import answers, patch_bytes

FOLDER = REPORT_FOLDERS[1]
ROLE = dict(plan='설계', code='구현', test='테스트', review='검수', preparation='작업 준비', validate='검증 명령', browser='브라우저 확인')
SEVERITIES = {'critical': '매우 높음', 'high': '높음', 'medium': '중간', 'low': '낮음'}
VALIDATION = {'pass': '통과', 'empty': '실행된 테스트 0건 (통과로 세지 않음)', 'fail': '실패'}
TOOL = dict(claude='Claude Code', codex='Codex', ollama='Ollama', validator='검증 명령')
STATUS = dict(running='진행 중', waiting_capacity='실행 대기', paused='일시정지', needs_model='담당 선택 필요', awaiting_plan='계획 확인 필요',
              awaiting_approval='변경 확인 필요', applying='반영 중', applied='원본 반영 완료', cancelled='종료됨', failed='실패',
              needs_review='반영 상태 확인 필요', preparing='준비 중', stopping='중단 중', succeeded='AI 응답 완료', stopped='중단됨',
              interrupted='서버 종료로 중단', dispatching='원격 확인 중')
MAX_DIFF = 12000


def _local(value):
    return datetime.fromisoformat(value).astimezone().strftime('%Y-%m-%d %H:%M')


def _cell(value):
    return ' '.join(str(value).split()).replace('|', '\\|')


def _table(head, rows):
    return ['| ' + ' | '.join(head) + ' |', '|' + '---|' * len(head)] + ['| ' + ' | '.join(_cell(cell) for cell in row) + ' |' for row in rows]


def _quote(text):
    """Model or user text as a quote block, so its own headings cannot restructure the report."""
    return ['> ' + line if line.strip() else '>' for line in text.strip().splitlines()]


def _changes(store, flow):
    """(files, patch text or None, note) of the flow's working copy against its base commit."""
    try:
        if flow.get('patch_file') and Path(flow['patch_file']).is_file():
            patch = Path(flow['patch_file']).read_bytes()
        elif flow.get('parent'):
            patch = patch_bytes(runs.detail(store, flow['parent']))
        else:
            return [], None, '아직 작업본이 없습니다.'
    except Exception:  # the working copy may be gone, remote or unreadable; the report is still useful
        return [], None, '작업본을 읽지 못해 변경 내용을 싣지 못했습니다.'
    text, files = patch.decode('utf-8', 'replace'), []
    for block in re.split(r'(?m)^(?=diff --git )', text):
        header = re.match(r'diff --git a/(.*?) b/(.*)', block)
        if header:
            lines = block.splitlines()
            files.append((header.group(2) if header.group(2) != '/dev/null' else header.group(1),
                          sum(1 for line in lines if line.startswith('+') and not line.startswith('+++')),
                          sum(1 for line in lines if line.startswith('-') and not line.startswith('---'))))
    return files, text, '' if files else '변경된 파일이 없습니다.'


def questions(flow):
    """The preparation's questions with the user's saved answer beside each one."""
    details = ((flow or {}).get('preparation') or {}).get('question_details') or []
    given = ((flow or {}).get('answers') or {}).get('items') or []
    return [dict(item, choice=given[index]['choice'] if index < len(given) else '', detail=given[index]['detail'] if index < len(given) else '')
            for index, item in enumerate(details)]


def build(store, task_id):
    task = c.detail(store, task_id)
    with store.connect() as db:
        board = db.execute('SELECT name,directory,device_id FROM boards WHERE id=?', (task['board_id'],)).fetchone()
    project = board['name'] if board else '삭제된 프로젝트'
    flows = workflows.listing(store, task_id)
    flow = flows[0] if flows else None
    history = sorted(runs.listing(store, task_id), key=lambda run: run['created_at'])
    status = STATUS.get(flow['status'], flow['status']) if flow else (STATUS.get(history[-1]['status'], history[-1]['status']) if history else '시작 전')
    if flow and flow.get('scheduled'):
        status = '시작 예약'
    if flow and flow.get('undone_at'):
        status = '원본 반영 취소됨'
    lines = ['# ' + task['title'] + ' — 작업 보고서', '', '- **프로젝트**: ' + project, '- **상태**: ' + status,
             '- **작업 생성**: ' + _local(task['created_at']), '- **보고서 생성**: ' + datetime.now().astimezone().strftime('%Y-%m-%d %H:%M'),
             '', '## 목표', ''] + _quote(task['goal']) + ['', '## 담당', '']
    members = [(ROLE[role], member) for role in c.ROLES for member in c.members((flow or task)['roles'][role])]
    lines += _table(['단계', 'AI 도구', '모델', '추론 노력'], [(label, TOOL.get(m['tool'], m['tool']), m.get('model') or '기본 모델', m.get('effort', '')) for label, m in members])
    files, patch, note = [], None, ''
    if flow:
        options = flow.get('automation', {})
        if options:
            heading = '야간 작업 보고서' if options['mode'] == 'night' else '이번 실행 요약'
            lines += ['', '## ' + heading, '', '실행 한도 %d회 · %d분 · 자동 수정 %d/%d회' %
                      (flow['max_runs'], flow['max_seconds']//60, flow['retries'], flow['max_retries'])]
            if options.get('start_at'):
                lines += ['예약 시각 ' + datetime.fromtimestamp(options['start_at']).strftime('%Y-%m-%d %H:%M')]
            if flow.get('usage'):
                lines += [''] + _table(['도구', '모델', '실행', '실패·중단', '누적 시간', '입력 / 출력 토큰 (보고 횟수)'],
                    [(r['tool'], r['model'] or '기본', str(r['count']), str(r['failures']),
                      '%d초' % round(r['seconds'] or 0),
                      '%d / %d (%d회)' % (r['inputs'],r['outputs'],r['measured']) if r['measured'] else '미보고')
                     for r in flow['usage']])
            for entry in options.get('events', []):
                lines += ['- ' + _local(entry['at']) + ' · ' + _cell(entry['message'])]
            extra = flow.get('followup', {})
            if extra.get('observations'):
                stale = ' (이후 코드가 바뀜)' if extra['digest'] != flow.get('verified_digest') else ''
                lines += ['', '### Chrome 추가 검증' + stale, '']
                for page in extra['observations']:
                    if 'steps' in page:
                        lines += ['- ' + _cell(page['path']) + ' · ' + _cell(page['title']), '']
                        lines += _table(['조작','관찰 결과'], [[s['action'],s['result']] for s in page['steps']])
                        continue
                    lines += ['- ' + _cell(page['path']) + ' · ' + ' / '.join(
                        '%d. %s' % (i, _cell(q)) for i, q in enumerate(page['questions'], 1))]
                    rows = []
                    for step in [page['initial'], *page['clicks']]:
                        label = '%d번 클릭' % step['question'] if 'question' in step else '시작'
                        rows.append([label] + [', '.join(str(i) for i,on in enumerate(step[k],1) if on)
                                               or '없음' for k in ('open','visible')])
                    lines += [''] + _table(['조작','펼쳐진 항목','답변이 보이는 항목'], rows)
            if options.get('criteria'):
                check = flow.get('criteria_check', {})
                names = {'pending':'미확인', 'implemented':'구현 확인', 'verified':'검증 완료'}
                values = check.get('items') if check.get('digest') == flow.get('verified_digest') else None
                lines += ['', '### 완료 조건', '']
                for i, item in enumerate(options['criteria']):
                    lines += ['- [%s] %s' % (names[values[i]] if values else '미확인', _cell(item))]
        brief = flow.get('preparation')
        if brief:
            lines += ['', '## 작업 준비', '', brief['objective'], '', '**확인한 근거**', ''] + ['- ' + item for item in brief['evidence']]
            lines += [''] + _table(['전문 역할', '단계', '목표', '완료 조건'], [(role['name'], ROLE.get(role['stage'], role['stage']), role['goal'], role['acceptance']) for role in brief['roles']])
            if brief.get('excluded'):
                lines += ['', '**제외한 역할**', ''] + ['- ' + item for item in brief['excluded']]
        asked = questions(flow)
        if asked:
            lines += ['', '## 결정 질문과 답변', '']
            for index, item in enumerate(asked):
                lines += ['%d. **%s**' % (index + 1, item['question'])]
                if item['options']:
                    lines += ['   - 선택지: ' + ' / '.join(item['options'])]
                lines += ['   - 답: ' + (' / '.join(filter(None, [item['choice'], item['detail']])) or '미응답 (승인으로 처리하지 않음)')]
            if (flow.get('answers') or {}).get('extra'):
                lines += ['', '추가 지시: ' + flow['answers']['extra']]
        if flow.get('plan'):
            approved = flow.get('approved_plan_revision')
            automatic = any(v.get('source') == 'automatic' and v['revision'] == approved for v in flow.get('plan_versions', []))
            label = '자동 승인한 계획' if automatic else '사용자가 승인한 계획'
            lines += ['', '## 작업 계획', '', '%s (버전 %d)' % (label, approved) if approved else '아직 승인하지 않은 계획 초안', ''] + _quote(flow['plan'])
        files, patch, note = _changes(store, flow)
        lines += ['', '## 변경 내용', '']
        if files:
            lines += _table(['파일', '추가', '삭제'], [(name, '+%d' % added, '-%d' % removed) for name, added, removed in files])
            lines += ['', '```diff'] + (patch[:MAX_DIFF] + ('\n… (이하 생략 · 전체는 작업 화면의 변경·검증 탭에서 확인)' if len(patch) > MAX_DIFF else '')).replace('```', '` ` `').splitlines() + ['```']
        else:
            lines += [note]
        lines += ['', '## 검증과 검수', '', '- 검증 명령: `' + ' '.join(flow['validation']).replace('`', "'") + '`', '- 프로그램 검증 결과: ' + VALIDATION.get(workflows.validation_result(flow), '이 코드의 결과 기록 없음'), '- 자동 수정: %d회 (최대 %d회)' % (flow.get('retries', 0), flow.get('max_retries', 0))]
        if workflows.validation_result(flow)=='pass' and flow['validation_result'].get('chrome_suite'):
            lines += ['', '### Google Chrome 격리 시험', ''] + _quote(flow['validation_result']['chrome_suite'])
        if (flow.get('review') or {}).get('summary'):
            lines += ['- 검수 판단: ' + ('문제 발견 · 사용자가 남은 지적을 그대로 두기로 결정' if flow['review'].get('accepted_by_user') else '결함 없음 · AI가 확인하지 못한 항목은 사용자가 직접 확인' if flow['review'].get('confirmed_by_user') else '승인'), ''] + _quote(str(flow['review']['summary']))
        elif flow.get('feedback'):
            lines += ['- 최근 검증·검수 결과:', ''] + _quote(flow['feedback'][-3000:])
        if flow.get('browser'):
            from . import browser_check
            past = '' if browser_check.current(flow) else ' (이후 코드가 바뀜)'
            lines += ['', '### 브라우저 확인' + past, ''] + _quote(browser_check.describe(flow['browser']))
        pending = flow.get('unverified_pending') if flow['status'] == 'paused' else None
        if pending:
            lines += ['', '### AI가 확인하지 못한 항목 (직접 확인 대기)', ''] + ['- %s — %s' % (_cell(i['item']), _cell(i['reason'] or '이유 없음')) for i in pending['result']['unverified']]
        if flow.get('confirmations'):
            lines += ['', '### 사용자가 직접 확인한 항목', '']
            for entry in flow['confirmations']:
                past = '' if entry['digest'] == flow.get('verified_digest') else ' (이후 코드가 바뀜)'
                lines += ['- %s%s · %s: %s%s' % (_local(entry['confirmed_at']), past, '이상 없음' if i['result'] == 'ok' else '문제 발견', _cell(i['item']), ' — ' + _cell(i['note']) if i['note'] else '') for i in entry['items']]
        if notes(flow):
            lines += ['', '### 고치지 않고 남긴 AI 지적', '', 'AI가 재구현할 만큼 중요하지 않다고 판단했거나, 사용자가 그대로 두기로 결정한 지적입니다.', ''] + ['- [%s%s] %s — %s: %s' % (SEVERITIES.get(n['severity'], n['severity']), ' · 사용자가 결정' if n.get('accepted') else '', _cell(n['title']), _cell(n['file']), _cell(n['evidence'])) for n in notes(flow)]
        if flow.get('error'):
            lines += ['', '**확인이 필요한 상태**: ' + flow['error']]
        if flow.get('revisions'):
            lines += ['', '## 수정 요청 이력', ''] + ['%d. %s — %s' % (index + 1, _local(item['created_at']), _cell(item['text'])) for index, item in enumerate(flow['revisions'])]
    direct = [run for run in history if not run.get('flow_id') and run.get('instruction')][-5:]
    if direct:
        lines += ['', '## 대화·직접 지시', '']
        for run in direct:
            reply = answers(store, run['id'], 4000, final_only=True)
            lines += ['**%s · %s · %s**' % (_local(run['created_at']), ROLE.get(run['role'], run['role']), TOOL.get(run['tool'], run['tool'])), ''] + _quote(run['instruction'])
            lines += ['', 'AI 답변:', ''] + (_quote(reply) if reply else ['(저장된 답변 없음)']) + ['']
    stage = {entry['run_id']: entry['stage'] for entry in (flow or {}).get('attempts', [])}
    def took(run):
        if not run['finished_at']:
            return '진행 중'
        seconds = int((datetime.fromisoformat(run['finished_at']) - datetime.fromisoformat(run['created_at'])).total_seconds())
        return '%d분 %d초' % divmod(seconds, 60) if seconds >= 60 else '%d초' % seconds
    if history:
        lines += ['', '## 실행 이력', ''] + _table(['시작', '단계', 'AI', '상태', '소요'], [
            (_local(run['created_at']), ROLE.get(stage.get(run['id'], run['role']), run['role']), TOOL.get(run['tool'], run['tool']) + (' · ' + run['model'] if run['model'] else ''),
             STATUS.get(run['status'], run['status']) + (' — ' + run['error'] if run.get('error') else ''), took(run)) for run in history])
    else:
        lines += ['', '아직 실행한 기록이 없습니다.']
    seconds = int(workflows.busy_seconds(history)) if history else 0
    stats = [(len(history), 'AI·검증 실행'), (len(files), '변경 파일'), ((flow or {}).get('retries', 0), '자동 수정'), ('%d분' % (seconds // 60) if seconds >= 60 else '%d초' % seconds, '실행 시간')]
    stamp = datetime.fromisoformat(task['created_at']).astimezone().strftime('%Y-%m-%d')
    clean = lambda text: re.sub(r'[^0-9A-Za-z가-힣._-]+', '-', text).strip('-.')[:60] or 'task'
    return dict(task=task, flow=flow, board=dict(board) if board else None, project=project, status=status, stats=stats,
                markdown=attachments.plain('\n'.join(lines) + '\n'), name='%s_%s_%s' % (stamp, clean(task['title']), task['id'][:6]), clean_project=clean(project))


def page(store, task_id, report=None):
    report = report or build(store, task_id)
    return report_html.task_page(project=report['project'], title=report['task']['title'], status=report['status'],
                                 when=datetime.now().astimezone().strftime('%Y.%m.%d %H:%M'), stats=report['stats'],
                                 summary=attachments.plain(report['task']['goal']), markdown=report['markdown'], name=report['name'])


def questions_page(store, task_id, report=None):
    report = report or build(store, task_id)
    asked = questions(report['flow'])
    if not asked:
        raise ValueError('이 작업에는 AI가 남긴 결정 질문이 없습니다.')
    return report_html.questions_page(project=report['project'], title=report['task']['title'], goal=attachments.plain(report['task']['goal']),
                                      when=datetime.now().astimezone().strftime('%Y.%m.%d'), questions=asked, name=report['name'] + '_결정질문')


def save(store, task_id):
    """Write the report (.md and .html, plus the question form when there are questions) and return the paths.

    They go to task-reports/ in the project folder when it is on this computer, otherwise to the data folder.
    """
    report = build(store, task_id)
    board = report['board']
    if board and not board['device_id'] and Path(board['directory']).is_dir():
        folder = Path(board['directory']) / FOLDER
    else:
        folder = store.path.resolve().parent / FOLDER / report['clean_project']
    folder.mkdir(parents=True, exist_ok=True)
    written = dict(markdown=folder / (report['name'] + '.md'), html=folder / (report['name'] + '.html'))
    written['markdown'].write_text(report['markdown'], encoding='utf-8')
    written['html'].write_text(page(store, task_id, report), encoding='utf-8')
    if questions(report['flow']):
        written['questions'] = folder / (report['name'] + '_결정질문.html')
        written['questions'].write_text(questions_page(store, task_id, report), encoding='utf-8')
    return {key: str(path) for key, path in written.items()}

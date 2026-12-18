"""Chrome evidence for an integrated worktree, before independent review."""
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from . import browser_check


def evaluate(store, state, run):
    report = browser_check.load(store, run['id'])
    if run['status'] not in ('succeeded', 'failed') or run.get('failure_kind') == 'validation_environment':
        raise ValueError('Google Chrome 실행 환경을 확인하세요. 코드 수정은 시작하지 않았습니다.')
    if (not isinstance(report,dict) or not isinstance(report.get('pages'),list)
            or not report['pages'] or report.get('skipped') or type(report.get('passed')) is not bool):
        raise ValueError('Google Chrome에서 확인한 화면이 없습니다. 검사 경로와 실행 기록을 확인하세요.')
    try:
        return evaluate_pages(state,run,report)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError('Google Chrome 검사 기록 형식이 올바르지 않습니다.') from exc


def evaluate_pages(state, run, report):
    pages = report['pages']
    if report['passed']:
        paths = state['browser']['paths'] or list(dict.fromkeys(p['path'] for p in pages))
        expected = [(path, view[0]) for path in paths for view in browser_check.VIEWPORTS]
        if [(p['path'], p['viewport']) for p in pages] != expected:
            raise ValueError('Google Chrome 검사 기록에 필요한 화면이 누락되었습니다.')
    failures = []
    paths = set()
    for page in pages:
        issues = list(page['problems'])
        size = page.get('measured')
        if size and size['content'] > size['screen'] + 1:
            issues.append('가로 넘침 %dpx' % (size['content'] - size['screen']))
        issues.extend(note for note in page['notes'] if note.startswith(('브라우저 오류:', '콘솔 오류:')))
        if issues:
            paths.add(page['path'])
            failures.append('%s (%s) %s' % (page['path'], page['viewport'], ' / '.join(issues)))
    if (run['status'] == 'succeeded') != report.get('passed') or (not report['passed'] and not failures):
        raise ValueError('Google Chrome 실행 상태와 화면 검사 결과를 확인하세요.')
    summary = browser_check.describe(report)
    if failures:
        summary = '\n'.join(failures)+'\n'+summary
    state['chrome_result'] = dict(run_id=run['id'], digest=state['integration_digest'],
                                  count=len(pages), passed=not failures,
                                  summary=summary[:3000])
    return failures, paths


def static_owner(state, paths, covers):
    """Use only checked static paths, never filenames printed by a page."""
    if state['browser']['command'] or not paths:
        return None
    owners = set()
    for path in paths:
        name = unquote(urlsplit(path).path[1:])
        if not name or name.startswith('/') or '..' in PurePosixPath(name).parts or '\\' in name:
            return None
        matches = [n['id'] for n in state['nodes'] if any(covers(p, name) for p in n['files'])]
        if len(matches) != 1:
            return None
        owners.add(matches[0])
    return next(iter(owners)) if len(owners) == 1 else None

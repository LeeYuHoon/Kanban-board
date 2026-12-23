"""데일리뉴스: 예약 작업이 하루에 한 파일씩 남긴 뉴스 정리를 읽는다.

파일은 기록 데이터베이스 옆 `daily-news/YYYY-MM-DD.json`에 있다. 앱은 읽기만 하고,
쓰는 쪽은 예약 작업(프롬프트)이다. 같은 날짜를 다시 수집하면 그 파일만 덮어쓰므로
날짜별 기록이 쌓이고 중복되지 않는다. 사람이나 모델이 쓴 파일이므로 항목마다 형식을
확인하고, 읽을 수 없는 파일은 목록에서 빼고 이름만 알린다.
"""
import json
import re
from datetime import date as Date

ROLES = ('dev', 'design', 'marketing')
DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
MAX_BYTES = 1048576
MAX_ITEMS = 40


def folder(store):
    return store.path.resolve().parent / 'daily-news'


def _text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ''


def _source(value):
    value = _text(value, 2000)
    return value if value.startswith(('https://', 'http://')) else ''


def _item(raw, summary=False):
    if not isinstance(raw, dict) or not _text(raw.get('title'), 300):
        return None
    item = {'emoji': _text(raw.get('emoji'), 8), 'title': _text(raw.get('title'), 300)}
    if summary:
        item['keywords'] = _text(raw.get('keywords'), 300)
    else:
        item['summary'] = _text(raw.get('summary'), 1200)
        item['source'] = _source(raw.get('source'))
    return item


def _items(raw, summary=False):
    if not isinstance(raw, list):
        return []
    return [item for item in (_item(x, summary) for x in raw[:MAX_ITEMS]) if item]


def read(path):
    if path.stat().st_size > MAX_BYTES:
        raise ValueError('파일이 너무 큽니다.')
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('date') != path.stem:
        raise ValueError('date 값이 파일 이름과 다릅니다.')
    Date.fromisoformat(path.stem)
    sections = data.get('sections')
    if not isinstance(sections, dict):
        raise ValueError('sections가 없습니다.')
    return {'date': path.stem, 'generated_at': _text(data.get('generated_at'), 40),
            'summary': _items(data.get('summary'), summary=True),
            # 키가 없는 직군은 받아보지 않은 날이고, 빈 목록은 소식이 없던 날이다.
            'sections': {role: _items(sections[role]) for role in ROLES if role in sections}}


def index(store):
    base = folder(store)
    days, invalid = [], []
    if base.is_dir():
        for path in sorted(base.glob('*.json'), reverse=True):
            if not DATE.match(path.stem):
                continue
            try:
                day = read(path)
            except (ValueError, OSError, UnicodeDecodeError) as exc:
                invalid.append({'file': path.name, 'reason': str(exc)[:200]})
                continue
            counts = {role: len(items) for role, items in day['sections'].items()}
            days.append({'date': day['date'], 'counts': counts, 'total': sum(counts.values())})
    return {'folder': str(base), 'roles': list(ROLES), 'days': days, 'invalid': invalid, 'status': status(store)}


def status(store):
    """이 컴퓨터의 마지막 수집 결과(daily_news_run이 남긴다). 없거나 깨졌으면 None."""
    base = store.path.resolve().parent
    value, setup = _json(base / 'daily-news-status.json'), _json(base / 'daily-news-config.json')
    if value is None and setup is None:
        return None
    result = {key: _text((value or {}).get(key), 400) for key in ('result', 'message', 'at', 'computer', 'date')}
    result['mode'] = _text((setup or {}).get('mode'), 20) or 'off'
    result['time'] = _text((setup or {}).get('at'), 5)
    result['configured'] = setup is not None   # 아직 고르지 않은 컴퓨터는 화면이 처음 안내를 띄운다.
    return result


def _json(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def day(store, value):
    if not DATE.match(value or ''):
        raise ValueError('날짜 형식이 올바르지 않습니다.')
    path = folder(store) / (value + '.json')
    if not path.is_file():
        raise LookupError('이 날짜의 데일리뉴스가 없습니다.')
    try:
        return read(path)
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError('파일을 읽지 못했습니다: ' + str(exc)[:200])

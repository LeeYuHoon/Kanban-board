"""Persistent, stale-while-refreshing model metadata. Never sends an AI prompt."""
import copy
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPConnection

from .model_transport import MetadataError, claude_metadata, codex_metadata

EFFORT_LABELS = {'none': '끄기', 'minimal': '최소', 'low': '낮음', 'medium': '보통',
                 'high': '높음', 'xhigh': '매우 높음', 'max': '최대', 'ultra': 'Ultra',
                 'on': '켜기', 'off': '끄기', 'default': '도구 기본값'}
NOTES = {'claude': 'Claude Code가 반환한 버전과 노력 단계입니다.',
         'codex': 'Codex가 반환한 모델과 노력 단계입니다.',
         'ollama': '이 컴퓨터에 설치된 Ollama 모델입니다.'}
CACHE_KEY = 'collaboration_model_catalog_v1'
DAY = 24 * 60 * 60
UNKNOWN_DEFAULT = '기본 모델 미확인 · 직접 선택'


def model(value, label, efforts):
    return {'value': value, 'label': label, 'efforts': efforts}


def levels(values):
    if not isinstance(values, list):
        return ['default']
    return list(dict.fromkeys(v for v in values if isinstance(v, str) and v in EFFORT_LABELS)) or ['default']


def valid_name(value):
    return isinstance(value, str) and 0 < len(value) <= 160 and all(ord(c) >= 32 for c in value)


def valid_models(models):
    return (isinstance(models, list) and 0 < len(models) <= 2001 and
            all(isinstance(m, dict) and (m.get('value') == '' or valid_name(m.get('value'))) and
                isinstance(m.get('label'), str) and 0 < len(m['label']) <= 350 and
                isinstance(m.get('efforts'), list) and 0 < len(m['efforts']) <= len(EFFORT_LABELS) and
                all(isinstance(e, str) and e in EFFORT_LABELS for e in m['efforts']) for m in models))


def version_label(identifier, fallback):
    # Derive version from the actual CLI ID; no release names/numbers are hardcoded.
    match = re.fullmatch(r'claude-([a-z][a-z-]*?)-(\d+(?:-\d+)*)(\[[^]]+\])?', identifier)
    if not match:
        return fallback + ' · ' + identifier
    parts = match[2].split('-')
    if len(parts[-1]) == 8:  # dated snapshot, not a version segment
        parts.pop()
    return match[1].replace('-', ' ').title() + ' ' + '.'.join(parts) + (match[3] or '')


def claude_models():
    rows = claude_metadata()
    if not isinstance(rows, list) or not rows:
        raise MetadataError('Claude 모델 목록이 비어 있습니다. 로그인·CLI 버전을 확인하세요.')
    result, seen, default_efforts = [], set(), ['medium']
    default_name = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        effort = levels(row.get('supportedEffortLevels'))
        if row.get('value') == 'default':
            default_efforts = effort
            default_name = row.get('resolvedModel')
        name = row.get('resolvedModel') or row.get('value')
        if not valid_name(name) or name in seen or name == 'default':
            continue
        label = str(row.get('displayName') or name)[:160]
        label = version_label(name, label) if name.startswith('claude-') else label + ' · 버전 미확인'
        result.append(model(name, label, effort))
        seen.add(name)
    if not result:
        raise MetadataError('Claude 모델 버전 정보를 읽지 못했습니다.')
    default_label = next((m['label'] + ' (기본)' for m in result
                          if m['value'] == default_name), UNKNOWN_DEFAULT)
    return {'models': [model('', default_label, default_efforts)] + result, 'note': NOTES['claude']}


def codex_models():
    rows = codex_metadata()
    result, seen, default_efforts = [], set(), ['medium']
    default_name = None
    for row in rows:
        if not isinstance(row, dict) or row.get('hidden'):
            continue
        name = row.get('model')
        if not valid_name(name):
            continue
        raw = row.get('supportedReasoningEfforts', [])
        effort = levels([e.get('reasoningEffort') for e in raw if isinstance(e, dict)] if isinstance(raw, list) else [])
        if row.get('isDefault'):
            default_efforts = effort
            default_name = name
        if name in seen:
            continue
        result.append(model(name, str(row.get('displayName') or name)[:160], effort))
        seen.add(name)
    if not result:
        raise MetadataError('Codex 모델 목록이 비어 있습니다. 로그인·CLI 버전을 확인하세요.')
    default_label = next((m['label'] + ' (기본)' for m in result
                          if m['value'] == default_name), UNKNOWN_DEFAULT)
    return {'models': [model('', default_label, default_efforts)] + result, 'note': NOTES['codex']}


def ollama_request(method, path, body=None):
    connection = HTTPConnection('127.0.0.1', 11434, timeout=0.5)
    try:
        connection.request(method, path, json.dumps(body) if body is not None else None,
                           {'Content-Type': 'application/json'})
        response = connection.getresponse()
        raw = response.read(2 * 1024 * 1024 + 1)
        if response.status != 200 or len(raw) > 2 * 1024 * 1024:
            raise MetadataError('Ollama 모델 정보를 읽지 못했습니다.')
        return json.loads(raw)
    finally:
        connection.close()


def ollama_models():
    entries = ollama_request('GET', '/api/tags').get('models')
    if not isinstance(entries, list) or len(entries) > 256:
        raise MetadataError('Ollama 모델 목록을 확인하지 못했습니다.')
    names = list(dict.fromkeys(e['name'] for e in entries if isinstance(e, dict) and valid_name(e.get('name'))))
    deadline = time.monotonic() + 18

    def info(name):
        if time.monotonic() >= deadline:
            raise MetadataError('Ollama 모델 정보 조회 시간이 초과되었습니다.')
        # A failed capability read fails this provider refresh, preserving the last good list.
        data = ollama_request('POST', '/api/show', {'model': name})
        thinking = data.get('thinking') or {}
        values = thinking.get('values', [])
        effort = levels([('on' if v else 'off') if type(v) is bool else v for v in values])
        return model(name, name, effort if effort != ['off'] else ['default'])

    with ThreadPoolExecutor(max_workers=4) as pool:
        models = list(pool.map(info, names))
    return {'models': [model('', '모델을 선택하세요' if models else '설치된 모델 없음', ['medium'])] + models,
            'note': NOTES['ollama']}


def empty_tool(tool):
    return {'models': [model('', 'Ollama 연결 필요' if tool == 'ollama' else UNKNOWN_DEFAULT, ['medium'])],
            'note': NOTES[tool], 'last_checked_at': None, 'last_attempt_at': None, 'error': None}


def stamp():
    return datetime.now(timezone.utc).isoformat()


def age(value):
    try:
        elapsed = time.time() - datetime.fromisoformat(value).timestamp()
        return elapsed if elapsed >= -300 else float('inf')
    except (TypeError, ValueError, OverflowError):
        return float('inf')


class Catalog:
    def __init__(self, store, fetchers=None):
        self.store = store
        self.fetchers = fetchers or {'claude': claude_models, 'codex': codex_models, 'ollama': ollama_models}
        self.lock = threading.Lock()
        self.tools = {t: empty_tool(t) for t in NOTES}
        self.refreshing = False
        self.worker = None
        self.scheduler = None
        self.stopped = threading.Event()
        self.last_manual = float('-inf')
        self.persistence_error = None
        try:
            saved = json.loads(store.setting(CACHE_KEY, '{}'))
            for tool in NOTES:
                entry = saved.get(tool)
                if not isinstance(entry, dict) or not valid_models(entry.get('models')):
                    continue
                self.tools[tool] = {**empty_tool(tool), **{k: entry.get(k) for k in
                    ('models', 'last_checked_at', 'last_attempt_at', 'error')}}
                # Older caches contain no resolved default. Keep explicit choices,
                # but refresh immediately instead of showing an opaque label for a day.
                for cached in self.tools[tool]['models']:
                    if cached['value'] == '' and cached['label'] == '도구 기본 모델':
                        cached['label'] = UNKNOWN_DEFAULT
                        self.tools[tool]['last_attempt_at'] = None
        except (ValueError, TypeError, AttributeError):
            pass

    def snapshot(self):
        with self.lock:
            return copy.deepcopy({'effort_labels': EFFORT_LABELS, 'tools': self.tools,
                                  'refreshing': self.refreshing, 'storage_error': self.persistence_error})

    def get(self):
        self.refresh()
        return self.snapshot()

    def refresh(self, force=False):
        with self.lock:
            if self.stopped.is_set() or self.refreshing:
                return
            if force and time.monotonic() - self.last_manual < 30:
                return
            due = [t for t in NOTES if force or age(self.tools[t]['last_attempt_at']) >= DAY]
            if not due:
                return
            self.last_manual = time.monotonic()
            self.refreshing = True
            self.worker = threading.Thread(target=self._refresh, args=(due,), daemon=True, name='model-catalog')
            self.worker.start()

    def _refresh(self, due):
        try:
            # Serial providers avoid starting two heavy CLIs together.
            for tool in due:
                if self.stopped.is_set():
                    break
                try:
                    value = self.fetchers[tool]()
                    if not isinstance(value, dict) or not valid_models(value.get('models')):
                        raise MetadataError('모델 목록 형식을 확인하지 못했습니다.')
                    problem = None
                except Exception as exc:
                    value = None
                    problem = str(exc) if isinstance(exc, MetadataError) else '목록 조회 실패. 설치·로그인·연결 상태를 확인하세요.'
                with self.lock:
                    entry = self.tools[tool]
                    entry['last_attempt_at'] = stamp()
                    entry['error'] = problem
                    if value is not None:
                        entry.update(models=value['models'], note=NOTES[tool], last_checked_at=stamp())
                    try:
                        self.store.set_setting(CACHE_KEY, json.dumps(self.tools, ensure_ascii=False))
                        self.persistence_error = None
                    except Exception:
                        self.persistence_error = '모델 목록을 디스크에 저장하지 못했습니다. 다음 실행 시 다시 확인합니다.'
        finally:
            with self.lock:
                self.refreshing = False

    def start(self):
        def schedule():
            while not self.stopped.is_set():
                self.refresh()
                self.stopped.wait(60)  # Handles sleep/wake and clock changes; CLI calls remain daily.
        self.scheduler = threading.Thread(target=schedule, daemon=True, name='model-catalog-clock')
        self.scheduler.start()

    def stop(self):
        self.stopped.set()
        if self.worker:
            self.worker.join(timeout=22)
        if self.scheduler:
            self.scheduler.join(timeout=1)

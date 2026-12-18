"""Press the buttons, tabs and switches of a page in the check's own Chrome and record what each one did.

Runs after the pages were measured and captured, on the same sandboxed Chrome (browser_check). Presses are real
mouse events. Copied text is recorded inside the page; the sandbox keeps the user's clipboard out of reach. A
project server works on a private copy, so a "delete" button can only delete from that copy.

An uncaught script error or a page that freezes after a press is a problem. Anything else is written down.
"""
import base64
import collections
import json
import time
from urllib.parse import urldefrag

from . import browser_check as b

MAX_CLICKS = 40      # on one page
MAX_ALIKE = 8        # of controls that repeat, such as one copy button per table row
MAX_ROW = 20         # of controls side by side in one kind of place
MAX_SHOTS = 3        # on one page
SECONDS = 60         # for one page
KIND = dict(button='버튼', tab='탭', check='선택 칸', select='목록', fold='접기', link='링크')

# Installed before the page's own scripts.
PREPARE = r'''(()=>{
const c={copied:[],changes:0,printed:0,invalid:0},keep=t=>{c.copied.push(String(t).slice(0,50000));};
Object.defineProperty(window,'__kanbanCheck',{value:c});
const board=navigator.clipboard;
c.writes=0;c.denied=0;c.unhandled=0;
const attempt=()=>{c.writes++;if(c.deny){c.denied++;throw new DOMException('Clipboard write denied','NotAllowedError');}};
window.addEventListener('unhandledrejection',e=>{if(c.denied&&e.reason?.name==='NotAllowedError')c.unhandled++;});
if(board)Object.defineProperties(board,{
writeText:{value:async t=>{attempt();keep(t);}},readText:{value:async()=>c.copied.at(-1)||''},
write:{value:async items=>{attempt();for(const i of items)keep(i.types.includes('text/plain')?await (await i.getType('text/plain')).text():'['+i.types.join(', ')+']');}}});
window.addEventListener('copy',e=>{const a=document.activeElement,own=a&&/^(INPUT|TEXTAREA)$/.test(a.tagName)?a.value.slice(a.selectionStart,a.selectionEnd):'';
const t=e.clipboardData?.getData('text/plain')||own||String(getSelection());if(t)keep(t);});
window.addEventListener('invalid',()=>{c.invalid++;},true);
window.print=()=>{c.printed++;};
new MutationObserver(list=>{c.changes+=list.length;}).observe(document,{subtree:true,childList:true,attributes:true,characterData:true});
})()'''

COMMON = r'''
const seen=e=>e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&e.getBoundingClientRect().width>1&&e.getBoundingClientRect().height>1;
const toggles=e=>e.tagName==='INPUT'&&/^(checkbox|radio)$/.test(e.type);
const named=e=>toggles(e)||/^(SELECT|TEXTAREA)$/.test(e.tagName)||(e.tagName==='INPUT'&&!/^(button|submit|reset|image)$/.test(e.type));
const text=e=>(e.getAttribute('aria-label')||(named(e)?e.labels?.[0]?.innerText||e.placeholder:e.tagName==='INPUT'?e.value:e.innerText)||e.title||e.name||e.id||e.tagName.toLowerCase()).trim().replace(/\s+/g,' ').slice(0,80);
const path=e=>{const parts=[];for(;e&&e.nodeType===1&&e!==document.documentElement;e=e.parentElement){let n=1;for(let s=e;(s=s.previousElementSibling);)if(s.tagName===e.tagName)n++;parts.unshift(CSS.escape(e.tagName.toLowerCase())+':nth-of-type('+n+')');}return 'html>'+parts.join('>');};
'''

DIALOG_OPENER = r'''const opensDialog=e=>e.matches('button,[role=button]')&&!(e.form&&e.type==='submit')&&
 (e.matches('[aria-haspopup=dialog],[popovertarget]')||/열기|팝업|모달|open|show dialog/i.test(text(e)));
'''

CONTROLS = '(()=>{' + COMMON + DIALOG_OPENER + r'''
const pick='button,summary,select,label,input[type=button],input[type=submit],input[type=reset],input[type=checkbox],input[type=radio],a[href^="#"],a:not([href])[onclick],[role=button],[role=tab],[role=menuitem],[role=switch],[role=checkbox],[role=radio],[onclick]';
const found=[];
for(const e of document.querySelectorAll(pick)){
if(found.length>=400)break;
if(!seen(e)||e===document.body||e.disabled||e.closest('[inert],[aria-disabled=true],fieldset:disabled'))continue;
if(e.tagName==='LABEL'&&!(e.control&&toggles(e.control)&&!seen(e.control)&&!e.control.disabled))continue;
if(e.tagName==='SELECT'&&[...e.options].filter(o=>!o.disabled).length<2)continue;
const role=e.getAttribute('role')||'',key=path(e);
const own=key.slice(key.lastIndexOf('>')),place=key.slice(0,-own.length).replace(/:nth-of-type\(\d+\)/g,'');
found.push({key,place,group:place+own,label:text(e),popup:opensDialog(e),
kind:e.tagName==='SELECT'?'select':toggles(e)||e.tagName==='LABEL'||/^(switch|checkbox|radio)$/.test(role)?'check':role==='tab'?'tab':e.tagName==='SUMMARY'?'fold':e.tagName==='A'&&role!=='button'?'link':'button'});
}
return found;})()'''

# Where to press, or what is in the way.
AIM = '(key=>{' + COMMON + r'''
const e=document.querySelector(key);if(!e||!seen(e)||e.disabled)return null;
e.scrollIntoView({block:'center',inline:'center',behavior:'instant'});
const r=[...e.getClientRects()].find(r=>r.width>1&&r.height>1);if(!r)return null;
const x=Math.min(innerWidth-1,Math.max(0,r.left+r.width/2)),y=Math.min(innerHeight-1,Math.max(0,r.top+r.height/2)),top=document.elementFromPoint(x,y);
return {x,y,label:text(e),select:e.tagName==='SELECT',hit:!!top&&(e===top||e.contains(top)||top.closest('label')?.control===e),cover:top?top.tagName.toLowerCase()+(top.id?'#'+top.id:''):''};
})(%s)'''

CHOOSE = r'''(key=>{const e=document.querySelector(key),open=[...e.options].filter(o=>!o.disabled),next=open[(open.indexOf(e.selectedOptions[0])+1)%%open.length];
e.value=next.value;next.selected=true;for(const name of ['input','change'])e.dispatchEvent(new Event(name,{bubbles:true}));return next.text.trim().slice(0,80);})(%s)'''

STATE = r'''(key=>{const c=window.__kanbanCheck||{copied:[],changes:0,printed:0,invalid:0},e=key&&document.querySelector(key),t=e?.tagName==='LABEL'?e.control:e;
return {lines:(document.body?.innerText||'').slice(0,200000).split('\n').map(s=>s.trim()).filter(Boolean),changes:c.changes,copied:c.copied,writes:c.writes||0,printed:c.printed,invalid:c.invalid,
values:JSON.stringify([...document.querySelectorAll('input,select,textarea')].slice(0,500).map(i=>[i.value,i.checked])),view:[scrollX,scrollY,String(getSelection()).length].join(),
checked:t&&(t.type==='checkbox'||t.type==='radio')?t.checked:null,url:location.href};})(%s)'''


def quoted(text, limit=80):
    return '“%s”' % b.clip(text, limit)


def pressed(item):
    return '%s %s 누른 뒤' % (quoted(item['label'], 60), KIND[item['kind']] + ('를' if item['kind'] in ('fold', 'link') else '을'))


def copied(text):
    rows = text.rstrip('\n').split('\n')
    columns = sorted({len(row.split('\t')) for row in rows})
    if columns[-1] > 1:
        shape = '%d줄 × %s열(탭 구분)' % (len(rows), '/'.join(map(str, columns[:4])))
    else:
        shape = '%d줄, %d자' % (len(rows), len(text))
    return '복사한 내용 %s: %s' % (shape, quoted(text.replace('\t', ' | ').replace('\n', ' ⏎ '), 240))


class Page:
    def __init__(self, browser, origin, path, prepare='', media=None):
        self.browser, self.origin, self.path = browser, origin, path
        self.tab = browser.call('Target.createTarget', url='about:blank')['targetId']
        self.session = browser.call('Target.attachToTarget', targetId=self.tab, flatten=True)['sessionId']
        for domain in ('Page', 'Runtime', 'Network'):
            self.call(domain + '.enable')
        name, width, height, mobile = b.VIEWPORTS[0]
        self.call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=mobile)
        self.call('Emulation.setFocusEmulationEnabled', enabled=True)
        self.call('Page.addScriptToEvaluateOnNewDocument', source=PREPARE + ';' + prepare)
        if media:
            self.call('Emulation.setEmulatedMedia', features=[dict(name='prefers-reduced-motion', value=media)])
        browser.call('Browser.setDownloadBehavior', behavior='deny', eventsEnabled=True)
        self.load()
        first = self.happened()
        self.known, self.external = set(first['errors']), bool(first['external'])

    def call(self, method, **params):
        return self.browser.call(method, self.session, **dict(dict(seconds=8), **params))

    def run(self, script):
        answer = self.call('Runtime.evaluate', expression=script, returnByValue=True)
        if 'exceptionDetails' in answer:
            raise ValueError('페이지 상태를 읽지 못했습니다.')
        return answer['result'].get('value')

    def state(self, key=None):
        return self.run(STATE % json.dumps(key))

    def load(self):
        """The page as a visitor first sees it."""
        self.call('Page.navigate', url='about:blank')
        self.call('Storage.clearDataForOrigin', origin=self.origin, storageTypes='all')
        self.browser.drain(.1)
        self.browser.events = []
        self.call('Page.navigate', url=self.origin + self.path)
        self.browser.wait('Page.loadEventFired', 10)
        self.browser.drain(.6)

    def settle(self):
        self.browser.drain(.3)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            started, ended = set(), set()
            for event in self.browser.events:
                if event['method'] == 'Network.requestWillBeSent':
                    started.add(event['params']['requestId'])
                elif event['method'] in ('Network.loadingFinished', 'Network.loadingFailed'):
                    ended.add(event['params']['requestId'])
            if started <= ended:
                return
            self.browser.drain(.2)

    def press(self, key):
        """Press one control. Returns the aim, with `chosen` for a list; None when it is not on the page."""
        aim = self.run(AIM % json.dumps(key))
        if not aim or not aim['hit']:
            return aim
        self.browser.events = []
        aim['before'] = self.state(key)
        if aim['select']:
            aim['chosen'] = self.run(CHOOSE % json.dumps(key))
        else:
            for kind in ('mouseMoved', 'mousePressed', 'mouseReleased'):
                self.call('Input.dispatchMouseEvent', type=kind, x=aim['x'], y=aim['y'], button='none' if kind == 'mouseMoved' else 'left', clickCount=0 if kind == 'mouseMoved' else 1)
        self.settle()
        return aim

    def happened(self):
        """What Chrome reported since the last press."""
        found = dict(errors=[], external=[], failed=[], status=[], dialogs=[], windows=[], downloads=[], moved=None)
        requests = {}
        for event in self.browser.events:
            method, params = event['method'], event['params']
            if method == 'Browser.downloadWillBegin':
                found['downloads'].append(params.get('suggestedFilename') or '이름 없음')
            if event.get('sessionId') != self.session:
                continue
            if method == 'Network.requestWillBeSent':
                requests[params['requestId']] = params['request']['url']
            elif method == 'Network.responseReceived' and params['response']['status'] >= 400 and not params['response']['url'].endswith('/favicon.ico'):
                found['failed'].append('%s (HTTP %d)' % (b.clip(params['response']['url'].replace(self.origin, ''), 160), params['response']['status']))
                found['status'].append((params.get('type'), params['response']['status']))
            elif method == 'Network.loadingFailed' and not params.get('canceled'):
                url = requests.get(params['requestId'], '')
                if url.startswith(('http:', 'https:')) and not url.startswith(self.origin + '/'):
                    found['external'].append(b.clip(url.split('?')[0], 160))
                elif url:
                    found['failed'].append('%s (%s)' % (b.clip(url.replace(self.origin, ''), 160), params.get('errorText', '')))
            elif method == 'Runtime.exceptionThrown':
                detail = params['exceptionDetails']
                found['errors'].append(b.clip((detail.get('exception') or {}).get('description') or detail.get('text', '')))
            elif method == 'Page.javascriptDialogOpening' and params.get('type') != 'beforeunload':
                found['dialogs'].append('%s %s%s' % (dict(alert='알림 창', confirm='확인 창', prompt='입력 창').get(params.get('type'), '대화상자'),
                                                     quoted(params.get('message', ''), 160), '' if params.get('type') == 'alert' else ' (취소로 답함)'))
            elif method == 'Page.windowOpen':
                found['windows'].append(b.clip(params.get('url', '').replace(self.origin, ''), 160) or '빈 창')
            elif method == 'Page.frameNavigated' and not params['frame'].get('parentId'):
                found['moved'] = params['frame'].get('url', '')
        return found

    def capture(self, target, width=b.VIEWPORTS[0][1]):
        height = min(4000, max(b.VIEWPORTS[0][2], self.run('document.documentElement.scrollHeight') or 0))
        data = self.call('Page.captureScreenshot', seconds=20, format='jpeg', quality=75, captureBeyondViewport=True,
                         clip=dict(x=0, y=0, width=width, height=height, scale=1))['data']
        target.write_bytes(base64.b64decode(data))
        return target.name

    def close(self):
        try:
            self.call('Target.closeTarget', targetId=self.tab, seconds=5)
        except (TimeoutError, ValueError) as exc:
            if isinstance(exc, b.Environment):
                raise


def outcome(aim, before, after, events, origin):
    """One line saying what the press did, and the lines of text it brought."""
    parts = [copied(text) for text in after['copied'][len(before['copied']):]] if not events['moved'] else []
    if aim.get('chosen'):
        parts.append('%s 선택' % quoted(aim['chosen']))
    elif after['checked'] is not None and after['checked'] != before['checked']:
        parts.append('켜짐' if after['checked'] else '꺼짐')
    parts += events['dialogs']
    parts += ['새 창 열기: ' + url for url in events['windows']] + ['파일 내려받기: ' + b.clip(name, 120) for name in events['downloads']]
    if events['moved']:
        parts.append('이동: ' + b.clip(events['moved'].replace(origin, ''), 160))
        return ' · '.join(parts), []
    if after['url'] != before['url']:
        parts.append('주소 변경: ' + b.clip(after['url'].replace(origin, ''), 160))
    if after['printed'] > before['printed']:
        parts.append('인쇄 창 열기')
    if after['invalid'] > before['invalid']:
        parts.append('필수 입력이 비어 있어 제출되지 않음')
    had, has = collections.Counter(before['lines']), collections.Counter(after['lines'])
    new = list(dict.fromkeys(line for line in after['lines'] if has[line] > had[line]))
    gone = sum((had - has).values())
    if new:
        parts.append('새로 보임: ' + ', '.join(quoted(line, 50) for line in new[:4]) + (' 외 %d줄' % (len(new) - 4) if len(new) > 4 else ''))
    if gone:
        parts.append('사라짐 %d줄' % gone)
    if not parts:
        quiet = after['changes'] == before['changes'] and after['values'] == before['values'] and after['view'] == before['view'] and not events['failed'] and not events['external']
        parts.append('눈에 띄는 반응 없음' if quiet else '글자 변화 없이 모양이나 입력값만 바뀜')
    return ' · '.join(parts), new


def denied_copy(page, item, entry):
    """Repeat one known write on a fresh page. Never change Chrome or OS permissions."""
    page.load()
    match = next((c for c in page.run(CONTROLS) if c['key']==item['key'] and c['label']==entry['label']), None)
    if not match:
        return
    page.run('window.__kanbanCheck.deny=true')
    aim = page.press(item['key'])
    if not aim or not aim['hit']:
        return
    denied, unhandled = page.run('[window.__kanbanCheck.denied,window.__kanbanCheck.unhandled]')
    if not denied:
        return
    events = page.happened()
    before = set(aim['before']['lines'])
    new = [line for line in page.state(item['key'])['lines'] if line not in before]
    feedback = ' / '.join(events['dialogs'] + new[:3])[:240] or '새 안내 문구 없음'
    if unhandled or events['errors']:
        feedback += ' · 처리되지 않은 오류 감지'
    entry['clipboard_denied'] = feedback
    entry['result'] += ' · 복사 권한 거부 모의 시험: ' + feedback


def explore(browser, origin, path, out, index, own_server, seconds=SECONDS):
    """Press what can be pressed on one page. Returns the clicks with their problems and notes."""
    result = dict(clicks=[], left=0, problems=[], notes=[])
    deadline, page = time.monotonic() + seconds, Page(browser, origin, path)
    shots = 0
    copy_target = None
    try:
        queue = [dict(item, via=[]) for item in page.run(CONTROLS)]
        known, alike = {item['key'] for item in queue}, collections.Counter()
        baseline = page.run(b.measuring(False))
        noted = {(item['name'], item['text']) for item in baseline['hidden']}
        overflow = baseline['overflow']
        while queue:
            if len(result['clicks']) >= MAX_CLICKS or time.monotonic() > deadline:
                result['left'] += len(queue)
                break
            item = queue.pop(0)
            if alike[item['group']] >= MAX_ALIKE or alike[item['place']] >= MAX_ROW:
                result['left'] += 1
                continue
            name = '%s %s' % (quoted(item['label'], 60), KIND[item['kind']])
            entry = dict(label=item['label'], kind=item['kind'], result='', fresh=False, screenshot=None)
            if item.get('popup') and not item['via']:
                entry['popup'] = True
            try:
                aim = page.press(item['key'])
                if not aim or not aim['hit']:
                    # An open dialog covers it, or an earlier press took it away: start over and walk back to it.
                    page.load()
                    entry['fresh'] = True
                    for key in item['via']:
                        page.press(key)
                    aim = page.press(item['key'])
                if not aim:
                    result['left'] += 1
                    continue
                alike.update((item['group'], item['place']))
                # The label may have changed since it was found, such as a count on the button.
                entry['label'] = aim['label']
                name = '%s %s' % (quoted(aim['label'], 60), KIND[item['kind']])
                if not aim['hit']:
                    entry['result'] = '다른 요소(%s)에 가려 누를 수 없음' % b.clip(aim['cover'], 60)
                    result['notes'].append(name + ': ' + entry['result'])
                    result['clicks'].append(entry)
                    continue
                events = page.happened()
                after = page.state(item['key'])
            except TimeoutError:
                entry['result'] = '누른 뒤 페이지가 응답하지 않음'
                result['clicks'].append(entry)
                result['problems'].append(name + ' 누른 뒤 페이지가 응답하지 않습니다.')
                result['left'] += len(queue)
                break
            entry['result'], new = outcome(aim, aim['before'], after, events, origin)
            result['clicks'].append(entry)
            if (not copy_target and not item['via'] and not events['moved']
                    and after['writes'] > aim['before']['writes']):
                copy_target = item, entry
            page.external = page.external or bool(events['external'])
            for text in dict.fromkeys(events['errors']):
                if text in page.known:
                    continue
                entry['result'] += ' · 스크립트 오류'
                if page.external:
                    result['notes'].append('%s 누른 뒤 오류 (외부 주소 차단의 영향일 수 있음): %s' % (name, text))
                elif events['failed'] and not own_server:
                    result['notes'].append('%s 누른 뒤 오류 (이 검사에는 서버가 없어 생긴 것일 수 있음): %s' % (name, text))
                else:
                    result['problems'].append('%s 누른 뒤 처리되지 않은 스크립트 오류: %s' % (name, text))
            if any(kind == 'Document' and status >= 500 for kind, status in events['status']) and own_server:
                result['problems'].append('%s 누른 뒤 페이지가 열리지 않습니다: %s' % (name, events['failed'][0]))
            elif events['failed']:
                result['notes'].append('%s 누른 뒤 실패한 요청: %s' % (name, ', '.join(dict.fromkeys(events['failed'][:3]))))
            if events['external']:
                result['notes'].append('%s 누르면 외부 주소를 사용합니다 (이 검사에서 차단됨, 결함이 아님): %s' % (name, ', '.join(dict.fromkeys(events['external'][:3]))))
            if events['moved']:
                page.load()
                continue
            if aim['before']['lines'] and not after['lines']:
                result['notes'].append(name + ' 누른 뒤 화면의 글자가 모두 사라졌습니다.')
            measured = page.run(b.measuring(False))
            for hidden in measured['hidden']:
                if (hidden['name'], hidden['text']) not in noted:
                    noted.add((hidden['name'], hidden['text']))
                    result['notes'].append('%s 누른 뒤 %s' % (name, b.hidden_text(hidden)))
            if measured['overflow'] > max(1, overflow):
                overflow = measured['overflow']
                result['notes'].append('%s 누른 뒤 가로로 %dpx 넘칩니다: %s' % (name, overflow, b.clip(', '.join(measured['wide']) or '요소 확인 필요')))
            if len(new) >= 3 and shots < MAX_SHOTS:
                entry['screenshot'] = page.capture(out / ('%d-click-%d.jpg' % (index, shots)))
                shots += 1
            fresh = [dict(found, via=item['via'] + [item['key']]) for found in page.run(CONTROLS) if found['key'] not in known]
            known.update(found['key'] for found in fresh)
            queue[:0] = fresh
        if copy_target and time.monotonic()+4 < deadline:
            try:
                denied_copy(page, *copy_target)
            except (ValueError, TimeoutError):
                result['notes'].append('복사 권한 거부 모의 시험을 마치지 못했습니다.')
    finally:
        page.close()
    for key in ('problems', 'notes'):
        unique = list(dict.fromkeys(result[key]))
        result[key] = unique[:b.MAX_NOTES] + (['클릭 확인 외 %d건' % (len(unique) - b.MAX_NOTES)] if len(unique) > b.MAX_NOTES else [])
    return result

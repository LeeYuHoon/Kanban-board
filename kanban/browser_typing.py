"""Type into the forms of a page in the check's own Chrome, send them, and record what the page answered.

Runs after the keyboard check (browser_keys) on the same sandboxed Chrome. Values are made up from the page's own
hints. After one ordinary entry, each field gets values that forms often mishandle, such as the numbers just inside
and outside a limit that the page itself mentions, and finally long text with a tag in it at both sizes.

Fields that are not there when the page opens count too: those a press brings up, such as a choice, a tab or a button
that opens a dialog, those that appear while the form is filled in, and the next step after a form is sent. Every such
form remembers the way to it, and each attempt walks that way again from a fresh page.

The check cannot know what a form should accept: it writes down what was accepted and what was refused. A script
error or a freeze is a problem, as after a press.
"""
import collections
import datetime
import json
import re
import time

from . import browser_check as b
from .browser_clicks import COMMON, CONTROLS, Page, outcome, pressed, quoted
from .browser_keys import QUIET, strike

MAX_FORMS = 4        # on one page
MAX_FIELDS = 12      # in one form
MAX_PROBES = 30      # unusual values on one page
MAX_OPENERS = 25     # presses that look for more fields on one page
OPEN_SECONDS = 25    # for those presses
SECONDS = 110        # for one page
TAG = '<b>kanban</b>'
LONG = '가나다라마바사아자차카타파하' * 4
EXAMPLE = re.compile(r'^(?:예시?\s*[:)]|e\.?g\.?[:,]?|ex[:.)])\s*', re.I)
COUNTED = re.compile(r'금액|가격|수량|개수|나이|인원|숫자|amount|price|quantity|count|\bage\b', re.I)
UNITS = {'억': 10 ** 8, '천만': 10 ** 7, '백만': 10 ** 6, '만': 10 ** 4, '천': 1000, '': 1}

FIELDS = '(()=>{' + COMMON + r'''
const no=/취소|닫기|삭제|지우기|초기화|이전|cancel|close|delete|remove|reset|clear|back/i,go=/추가|만들|등록|저장|보내|보냈|확인|제출|남기|참여|올리|계속|주문|결제|예약|검색|로그인|가입|계산|다음|완료|신청|적용|시작|변환|add|create|save|send|submit|search|sign|log ?in|next|done|^ok$|^go$|apply|start|calc|convert/i;
const sender=e=>{if(e.form){const own=[...e.form.elements].filter(b=>/^(submit|image)$/.test(b.type)&&seen(b));if(own.length)return own[0];}
for(let p=e.parentElement;p;p=p.parentElement){const near=[...p.querySelectorAll('button,input[type=button],[role=button]')].filter(b=>seen(b)&&b.type!=='reset'&&(!b.form||b.form===e.form)&&e.compareDocumentPosition(b)&4&&go.test(text(b))&&!no.test(text(b)));if(near.length)return near[0];if(p===e.form)break;}
// A form whose buttons say nothing known: its last one, below the fields.
return e.form?[...e.form.elements].filter(b=>b.tagName==='BUTTON'&&b.type==='button'&&seen(b)&&e.compareDocumentPosition(b)&4&&!no.test(text(b))).at(-1)||null:null;};
const found=[],groups=new Set();
for(const e of document.querySelectorAll('input,textarea,select')){
const type=e.tagName==='INPUT'?e.type:e.tagName.toLowerCase();
if(/^(hidden|submit|button|reset|image|file|range|color|week)$/.test(type)||e.disabled||e.readOnly||e.closest('[inert],fieldset:disabled'))continue;
const drawn=toggles(e)?seen(e)||[...(e.labels||[])].some(seen):seen(e);if(!drawn)continue;
if(type==='checkbox'&&!e.required)continue;
if(type==='radio'){if(groups.has(e.name)||document.querySelector('input[type=radio]:checked[name="'+CSS.escape(e.name)+'"]'))continue;groups.add(e.name);}
const b=sender(e);
found.push({key:path(e),label:text(e),type,mode:e.inputMode||'',hint:e.placeholder||'',min:e.min||'',max:e.max||'',least:e.minLength>0?e.minLength:0,most:e.maxLength>0?e.maxLength:0,
required:e.required||e.getAttribute('aria-required')==='true',size:parseFloat(getComputedStyle(e).fontSize),form:e.form?path(e.form):b?path(b):'',send:b?path(b):null,sendLabel:b?text(b):''});
}
return found;})()'''

# Ready to type: focused, with what was there selected.
READY = r'''(key=>{const e=document.querySelector(key);if(!e||!e.checkVisibility()||e.disabled)return null;e.scrollIntoView({block:'center',behavior:'instant'});e.focus();e.select?.();return e.value.length;})(%s)'''
# Dates, lists and boxes: the native setter, so frameworks that watch the property notice it too.
SET = r'''((key,value)=>{const e=document.querySelector(key);if(!e)return null;e.focus();
if(/^(checkbox|radio)$/.test(e.type)){if(!e.checked)e.click();return 'on';}
if(e.tagName==='SELECT'&&value===null){const o=[...e.options].find(o=>!o.disabled&&o.value!=='');if(!o)return null;value=o.value;}
Object.getOwnPropertyDescriptor(Object.getPrototypeOf(e),'value').set.call(e,value);for(const n of ['input','change'])e.dispatchEvent(new Event(n,{bubbles:true}));
return e.tagName==='SELECT'?e.selectedOptions[0]?.text.trim()||e.value:e.value;})(%s,%s)'''
CARET = r'''(key=>{const e=document.querySelector(key);let at=null;try{at=e.selectionStart;}catch{}return [e.value,at];})(%s)'''
PLACE = r'''((key,at)=>{const e=document.querySelector(key);try{e.setSelectionRange(at,at);return true;}catch{return false;}})(%s,%d)'''
# What the page says about each field now. Help text that was there before is told apart by comparing.
SAID = r'''(keys=>keys.map(key=>{const e=document.querySelector(key);if(!e||!e.checkVisibility())return null;
const ids=((e.getAttribute('aria-describedby')||'')+' '+(e.getAttribute('aria-errormessage')||'')).split(/\s+/).filter(Boolean);
return {value:/^(checkbox|radio)$/.test(e.type)?String(e.checked):e.value,invalid:e.getAttribute('aria-invalid')==='true',native:e.validity&&!e.validity.valid&&!e.form?.noValidate?e.validationMessage:'',
said:ids.map(i=>document.getElementById(i)).filter(n=>n&&n.checkVisibility()).map(n=>n.innerText.trim()).filter(Boolean)};}))(%s)'''
KEPT = r'''[...Object.keys(localStorage).map(k=>'localStorage '+k),...Object.keys(sessionStorage).map(k=>'sessionStorage '+k),...document.cookie.split(';').map(c=>c.split('=')[0].trim()).filter(Boolean).map(k=>'cookie '+k)]'''
MADE = "[...document.querySelectorAll('b')].some(e=>e.textContent==='kanban')"


class Stuck(Exception):
    """The page went away, lost a field or did not bring it up again; start again from a fresh page."""


def ident(field):
    # A tab may put other fields in the very same place, so the place alone does not tell them apart.
    return field['key'], field['type'], field['label']


def grouped(fields):
    groups = {}
    for field in fields:
        groups.setdefault(field['form'] or field['key'], []).append(field)
    return list(groups.values())


def digits(field):
    return field['type'] == 'number' or field['type'] in ('text', 'tel') and (field['mode'] in ('numeric', 'decimal') or bool(COUNTED.search(field['label'])))


def day(offset):
    return (datetime.date.today() + datetime.timedelta(offset)).isoformat()


def whole(text):
    try:
        return int(float(text))
    except (ValueError, OverflowError):
        return None


def sample(field):
    """An ordinary value for one field, from the page's own example where it gives one."""
    kind, hint, label = field['type'], field['hint'].strip(), field['label']
    if kind == 'date':
        value = day(7)
        return field['min'] if field['min'] > value else field['max'] if field['max'] and field['max'] < value else value
    if kind in ('time', 'month', 'datetime-local'):
        return dict(time='12:00', month=day(31)[:7]).get(kind, day(7) + 'T12:00')
    if EXAMPLE.match(hint):
        value = EXAMPLE.sub('', hint)
        value = re.sub(r'[^\d.-]', '', value) if digits(field) else value
    elif digits(field):
        low, high = whole(field['min']), whole(field['max'])
        value = re.sub(r'\D', '', hint) or str((low + high) // 2 if low is not None and high is not None else low if low is not None else min(10000, high) if high is not None else 3 if re.search('나이|수량|개수|인원', label) else 10000)
    elif kind == 'email' or re.search('이메일|e-?mail', label, re.I):
        value = 'test@example.com'
    elif kind == 'tel' or re.search('전화|휴대폰|phone', label, re.I):
        value = '010-0000-0000'
    elif kind == 'url':
        value = 'https://example.com/'
    elif kind == 'password':
        value = 'Example-1234'
    else:
        value = '예시 ' + label[:12]
    value = value.ljust(field['least'], '0' if digits(field) else '가')
    return value[:field['most']] if field['most'] else value


def numbers(text):
    """Amounts in a message: “1천 원 이상 1,000만 원 미만” gives 1000 and 10000000."""
    found = [int(value.replace(',', '')) * UNITS[unit] for value, unit in re.findall(r'(\d[\d,]*)\s*(억|천만|백만|만|천|)', text) if value.replace(',', '')]
    return list(dict.fromkeys(value for value in found if value < 10 ** 12))[:2]


def probes(field, strict):
    kind = field['type']
    if kind == 'date':
        return [day(-1), day(0), day(1)]
    if digits(field):
        limits = [value for value in (whole(field['min']), whole(field['max'])) if value is not None]
        return [str(near) for value in limits for near in (value - 1, value, value + 1)] + (['0', '-1', '1.5'] if kind == 'number' else ['12a3', '0']) + ['99999999999']
    if kind == 'email':
        return ['example']
    if kind in ('text', 'search', 'textarea', 'password') and (field['required'] or not strict and kind != 'textarea'):
        return ['   ']
    return []


def shown(value):
    return '공백만' if value and not value.strip() else quoted(value, 40)


class Form:
    """One form on an open page, and how to fill and send it."""

    def __init__(self, page, fields, own_server, result, opened):
        """`opened` loads the page and brings the fields up; they are there now."""
        self.page, self.own_server, self.result, self.opened = page, own_server, result, opened
        self.fields, self.keys, self.values, self.help, self.skipped = [], [], {}, [], 0
        self.button, self.label = fields[-1]['send'], fields[-1]['sendLabel']
        self.known = {ident(field) for field in page.run(FIELDS)}
        self.take(fields)

    def take(self, fields):
        taken = fields[:MAX_FIELDS - len(self.fields)]
        self.skipped += len(fields) - len(taken)
        self.fields += taken
        self.keys = [field['key'] for field in self.fields]
        self.values.update((field['key'], sample(field)) for field in taken)
        # What is said before anything is typed in them is help, not an answer.
        self.help += [set(entry['said']) if entry else set() for entry in self.said()[len(self.help):]]
        return taken

    def grow(self):
        """Fields of this form that appeared while it was filled in, such as those that depend on a list."""
        now = [field for field in self.page.run(FIELDS) if field['form'] == self.fields[0]['form']]
        if now:
            self.button, self.label = now[-1]['send'], now[-1]['sendLabel']
        new = [field for field in now if ident(field) not in self.known and field['key'] not in self.keys]
        self.known.update(map(ident, new))
        return self.take(new)

    def said(self):
        return self.page.run(SAID % json.dumps(self.keys))

    def put(self, field, value):
        """Enter one value the way a person would. Returns the value the field then holds."""
        page, key = self.page, json.dumps(field['key'])
        if field['type'] in ('select', 'checkbox', 'radio', 'date', 'time', 'month', 'datetime-local'):
            held = page.run(SET % (key, json.dumps(None if field['type'] == 'select' else value)))
            page.browser.drain(.05)
            return held
        before = page.run(READY % key)
        if before is None:
            raise Stuck
        if before:
            strike(page, 'Backspace')
        self.write(value)
        page.browser.drain(.05)
        return page.run(CARET % key)[0]

    def write(self, value):
        if len(value) > 40:
            parts = [part for line in value.split('\n') for part in ('\n', line)][1:]
        else:
            parts = list(value)
        for part in parts:
            if part == '\n':
                strike(self.page, 'Enter')
            elif len(part) == 1 and 32 <= ord(part) < 127:
                self.page.call('Input.dispatchKeyEvent', type='keyDown', key=part, text=part, unmodifiedText=part)
                self.page.call('Input.dispatchKeyEvent', type='keyUp', key=part)
            elif part:
                self.page.call('Input.insertText', text=part)

    def fill(self, values=None):
        for field in self.fields:
            self.put(field, (values or self.values).get(field['key'], self.values[field['key']]))

    def fresh(self):
        self.opened()
        self.fill()

    def complain(self, events, where):
        """What Chrome reported, judged as after a press."""
        page, result = self.page, self.result
        page.external = page.external or bool(events['external'])
        for text in dict.fromkeys(events['errors']):
            if text in page.known:
                continue
            doubtful = page.external or (events['failed'] and not self.own_server)
            result['notes' if doubtful else 'problems'].append('입력: %s %s: %s' % (where, '오류 (외부 주소 차단이나 서버 없음의 영향일 수 있음)' if doubtful else '처리되지 않은 스크립트 오류', text))
        if any(kind == 'Document' and status >= 500 for kind, status in events['status']) and self.own_server:
            result['problems'].append('입력: %s 페이지가 열리지 않습니다: %s' % (where, events['failed'][0]))
        elif events['failed']:
            result['notes'].append('입력: %s 실패한 요청: %s' % (where, ', '.join(dict.fromkeys(events['failed'][:3]))))
        if events['external']:
            result['notes'].append('입력: %s 외부 주소를 사용합니다 (이 검사에서 차단됨, 결함이 아님): %s' % (where, ', '.join(dict.fromkeys(events['external'][:3]))))

    def send(self, where):
        """Send the form. `refused` maps a field's key to the page's words about it."""
        page, key = self.page, self.button
        page.browser.events = []
        if key:
            aim = page.press(key)
            if not aim:
                return dict(text='보내는 버튼이 꺼져 있어 누를 수 없음', refused={}, off=True, moved=None, gone=False, new=[])
            if not aim['hit']:
                return dict(text='보내는 버튼이 다른 요소(%s)에 가려 누를 수 없음' % b.clip(aim['cover'], 60), refused={}, off=True, moved=None, gone=False, new=[])
            before = aim['before']
        else:
            before = page.state()
            single = next((field for field in reversed(self.fields) if field['type'] not in ('textarea', 'select', 'checkbox', 'radio')), None)
            if single:
                page.run(READY % json.dumps(single['key']))
                strike(page, 'Enter')
            page.settle()
        events, after = page.happened(), page.state()
        self.complain(events, where)
        before['checked'] = after['checked'] = None
        text, new = outcome({}, before, after, events, page.origin)
        answer = dict(text=text, refused={}, off=False, moved=events['moved'], gone=False, new=new)
        if not events['moved']:
            now = self.said()
            answer['gone'] = all(entry is None for entry in now)
            for field, help, entry in zip(self.fields, self.help, now):
                if entry and not answer['gone']:
                    words = [line for line in entry['said'] if line not in help]
                    if not words and entry['native'] and after['invalid'] > before['invalid']:
                        words = [entry['native']]
                    if words or entry['invalid']:
                        answer['refused'][field['key']] = b.clip(' '.join(words), 120) or '잘못된 값으로 표시됨'
        return answer


def enter(form, entry):
    """The ordinary values, one field after another, with what each one changed on the page."""
    page, waiting = form.page, list(form.fields)
    while waiting:
        field = waiting.pop(0)
        page.browser.events, before = [], page.state()
        value = form.values[field['key']]
        held = form.put(field, value)
        page.browser.drain(.15)
        after = page.state()
        had = set(before['lines'])
        item = dict(label=field['label'], typed=held if field['type'] in ('select', 'checkbox', 'radio') else value, held=held, type=field['type'], mode=field['mode'], size=field['size'],
                    new=[b.clip(line, 60) for line in dict.fromkeys(after['lines']) if line not in had][:3], middle=None)
        form.complain(page.happened(), quoted(field['label'], 60) + '에 적은 뒤')
        # A field that rewrites its value often loses the cursor when the middle is edited. A seventh digit moves
        # the separators, so the value really is rewritten.
        if held and held != value and digits(field):
            start = form.put(field, '123456')
            if page.run(PLACE % (json.dumps(field['key']), 2)):
                form.write('9')
                page.browser.drain(.05)
                text, at = page.run(CARET % json.dumps(field['key']))
                item['middle'] = dict(start=start, value=text, after=bool(at and text[at - 1:at] == '9'))
            form.put(field, value)
        entry['fields'].append(item)
        if not waiting:
            waiting = form.grow()
    entry.update(send=form.label, skipped=form.skipped)


def back(form, entry, controls):
    """After sending, whether a button that appeared leads back to the form with its values."""
    page, wanted = form.page, [item and item['value'] for item in entry.pop('held')]
    for control in [item for item in page.run(CONTROLS) if item['key'] not in controls and item['kind'] == 'button'][:2]:
        page.browser.events = []
        if not page.press(control['key']):
            continue
        events = page.happened()
        form.complain(events, '보낸 뒤 %s 버튼을 누른 뒤' % quoted(control['label'], 60))
        if events['moved']:
            return
        now = form.said()
        if any(now):
            entry['back'] = dict(label=control['label'], kept=[item and item['value'] for item in now] == wanted)
            return


def unusual(form, entry, base, deadline, budget):
    """One field at a time gets an unusual value, the rest stay ordinary."""
    page, strict = form.page, any(field['required'] for field in form.fields)
    ready = False
    for field in form.fields:
        queue, tried, limits, cleared = probes(field, strict), set(), set(), None
        entry['probes'].append(dict(label=field['label'], tries=[], cleared=None))
        tries = entry['probes'][-1]['tries']
        while queue:
            value = queue.pop(0)
            if value in tried or value == form.values[field['key']]:
                continue
            if budget[0] <= 0 or time.monotonic() > deadline:
                entry['left'] += 1 + len(queue)
                break
            tried.add(value)
            budget[0] -= 1
            if not ready:
                form.fresh()
            ready = False
            try:
                quiet = set(page.state()['lines'])
                held = form.put(field, value)
                answer = form.send('%s에 %s을(를) 적어 보낸 뒤' % (quoted(field['label'], 60), shown(value)))
            except Stuck:
                form.fresh()
                continue
            words = answer['refused'].get(field['key'])
            passed = not answer['refused'] and not answer['off'] and (answer['moved'], answer['gone']) == (base['moved'], base['gone']) and (base['gone'] or base['moved'])
            tries.append(dict(value=value, held=held if held != value else None, verdict='refused' if words or answer['off'] else 'accepted' if passed else 'other', text=words or answer['text']))
            if digits(field) and len(limits) < 2 and not passed and not answer['moved']:   # a lower and an upper one
                near = [n for n in numbers(words or ' '.join(answer['new'][:3])) if n not in limits and str(n) != value][:2 - len(limits)]
                limits.update(near)
                queue = [str(n) for value in near for n in (value - 1, value, value + 1) if n >= 0] + queue
            if not answer['moved'] and not answer['gone']:
                form.put(field, form.values[field['key']])
                if words and cleared is None:
                    page.browser.drain(.15)
                    cleared = entry['probes'][-1]['cleared'] = not [line for line in page.state()['lines'] if line not in quiet and line in words]
                ready = bool(answer['refused'])
        if not tries:
            entry['probes'].pop()


def stretch(form, entry, name, capture):
    """Long text with a tag in it, at both sizes: does it stay text, and does the page still fit?"""
    page, texts = form.page, [field for field in form.fields if field['type'] in ('text', 'search', 'textarea') and not digits(field) and not (field['most'] and field['most'] < 20)]
    if not texts:
        return
    values = {field['key']: LONG + ' ' + TAG if field['type'] != 'textarea' else '첫 줄\n' + LONG * 2 + '\n' + TAG for field in texts}
    entry['long'] = dict(tag=False, sizes=[])
    for viewport, width, height, mobile in b.VIEWPORTS:
        page.call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=mobile)
        page.load()
        empty = page.run(b.measuring(mobile))
        known, size = {item['name'] for item in empty['hidden']}, dict(viewport=viewport, over=0)
        if entry['way']:
            form.opened()
            if mobile:   # the presses looked at the wide page only
                now = page.run(b.measuring(mobile))
                where = '입력: %s에서 %s' % (b.LABEL[viewport], entry['way'])
                if now['overflow'] > max(1, empty['overflow']):
                    size['over'] = now['overflow']
                    form.result['notes'].append('%s 가로로 %dpx 넘칩니다: %s' % (where, now['overflow'], b.clip(', '.join(now['wide']) or '요소 확인 필요')))
                form.result['notes'] += [where + ' ' + b.hidden_text(item) for item in now['hidden'] if item['name'] not in known]
                known |= {item['name'] for item in now['hidden']}
        for when in ('적은 뒤', '적어 보낸 뒤'):
            if when == '적은 뒤':
                form.fill(values)
                page.browser.drain(.2)
            else:
                answer = form.send('긴 글을 적어 보낸 뒤')
                if answer['moved']:
                    break
            entry['long']['tag'] = entry['long']['tag'] or page.run(MADE)
            now = page.run(b.measuring(mobile))
            where = '입력: %s에서 긴 글을 %s' % (b.LABEL[viewport], when)
            if now['overflow'] > max(1, empty['overflow'], size['over']):
                size['over'] = now['overflow']
                form.result['notes'].append('%s 가로로 %dpx 넘칩니다: %s' % (where, now['overflow'], b.clip(', '.join(now['wide']) or '요소 확인 필요')))
            for hidden in now['hidden']:
                if hidden['name'] not in known:
                    known.add(hidden['name'])
                    form.result['notes'].append(where + ' ' + b.hidden_text(hidden))
            if mobile and when == '적은 뒤':
                capture('긴 글을 적은 모바일 화면', width)
        entry['long']['sizes'].append(size)
    if entry['long']['tag']:
        form.result['notes'].append('입력: 적은 %s가 글자가 아니라 실제 HTML로 처리됩니다. 다른 사람이 적은 내용을 보여 주는 화면이면 보안 문제입니다.' % TAG)


def presses(page, keys):
    """Open the page and press `keys` one after another."""
    page.load()
    for key in keys:
        aim = page.press(key)
        if not aim or not aim['hit']:
            raise Stuck


def reveal(page, base, clicks, deadline):
    """Presses that bring up fields which are not there when the page opens, and how many were not tried."""
    known, sends, ways, shapes, left = {ident(field) for field in base}, {field['send'] for field in base}, [], set(), 0
    results = collections.defaultdict(set)
    for click in clicks:
        results[click['label']].add(click['result'])
    quiet = {label for label, texts in results.items() if texts == {QUIET}}
    queue = [dict(item, via=[]) for item in page.run(CONTROLS)]
    controls, alike, tries, clean = {item['key'] for item in queue}, collections.Counter(), 0, True
    while queue:
        item = queue.pop(0)
        # Sending an empty form is not a way to more fields, and the rows of a table open the same form.
        if item['key'] in sends or item['label'] in quiet or item['kind'] != 'check' and alike[item['group']] >= 2:
            continue
        if tries >= MAX_OPENERS or len(ways) >= MAX_FORMS or time.monotonic() > deadline:
            left += 1
            continue
        alike[item['group']] += 1
        tries += 1
        steps = item['via'] + [item['key']]
        aim = page.press(item['key'])
        if not aim or not aim['hit']:
            try:
                presses(page, steps)
            except Stuck:
                clean = False
                continue
            clean = not item['via']
        if page.happened()['moved']:
            page.load()
            clean = True
            continue
        fields = page.run(FIELDS)
        if any(ident(field) not in known for field in fields):
            if not clean or item['via']:   # it may have taken an earlier press as well
                try:
                    presses(page, steps)
                    fields = page.run(FIELDS)
                except Stuck:
                    fields = []
            found = [group for group in grouped(fields) if any(ident(field) not in known for field in group)]
            shape = frozenset(ident(field) for group in found for field in group)
            if found and shape not in shapes:
                shapes.add(shape)
                ways.append(dict(text=pressed(item), keys=steps, groups=found, all={ident(field) for field in fields}))
            page.load()
            clean = True
            continue
        clean = False
        fresh = [dict(found, via=steps) for found in page.run(CONTROLS) if found['key'] not in controls]
        controls.update(found['key'] for found in fresh)
        queue[:0] = fresh
    return ways, left


def covered(group, ways):
    """Whether a way shows the same fields and more, such as after one choice of this very group."""
    return any(all(ident(field) in shape or field['type'] == 'radio' and ident(field) not in way['all'] for field in group)
               for way in ways for shape in [{ident(field) for found in way['groups'] for field in found}])


def explore(browser, origin, path, out, index, own_server, clicks=(), seconds=SECONDS):
    """Fill and send the forms of one page, also those that a press brings up."""
    result, deadline, budget = dict(forms=[], left=0, openers_left=0, problems=[], notes=[]), time.monotonic() + seconds, [MAX_PROBES]
    page, shots, done = Page(browser, origin, path), [], 0
    try:
        base, controls = page.run(FIELDS), {item['key'] for item in page.run(CONTROLS)}
        ways, result['openers_left'] = reveal(page, base, clicks, time.monotonic() + min(OPEN_SECONDS, seconds / 4))
        queue = [dict(way='', fields=group, opened=page.load) for group in grouped(base) if not covered(group, ways)]
        queue += [dict(way=way['text'], fields=group, opened=lambda keys=way['keys']: presses(page, keys)) for way in ways for group in way['groups']]
        while queue:
            job = queue.pop(0)
            fields, now = job['fields'], time.monotonic()
            if done >= MAX_FORMS or now > deadline - 10:
                result['left'] += len(fields)
                continue
            # The first form must not use up the time of the others.
            share = now + (deadline - now) / min(len(queue) + 1, MAX_FORMS - done)
            done += 1
            entry = dict(way=job['way'], send=fields[-1]['sendLabel'], fields=[], result='', stuck=False, back=None, probes=[], left=0, long=None, stored=[], shots=[], skipped=0)

            def capture(what, width=b.VIEWPORTS[0][1]):
                if len(shots) < 2 * MAX_FORMS:
                    name = '%d-typed-%d.jpg' % (index, len(shots))
                    shots.append(name)
                    entry['shots'].append(dict(name=page.capture(out / name, width), what=what))
            try:
                job['opened']()
                form = Form(page, fields, own_server, result, job['opened'])
                enter(form, entry)
                result['forms'].append(entry)
                entry['held'] = form.said()
                base = form.send('예시 값을 보낸 뒤')
                if base['refused']:   # once more, with a number the page asked for
                    for field in form.fields:
                        near = numbers(base['refused'].get(field['key'], '')) if digits(field) else []
                        if near:
                            form.values[field['key']] = str(near[0])
                            form.put(field, str(near[0]))
                    entry['held'], again = form.said(), form.send('예시 값을 고쳐 보낸 뒤')
                    base = again
                entry['result'] = base['text']
                entry['stored'] = [] if base['moved'] else page.run(KEPT)[:8]
                capture('예시 값을 보낸 뒤')
                entry['stuck'] = bool(base['refused'] or base['off'])
                if not base['moved'] and base['gone']:
                    later = [field for field in page.run(FIELDS) if ident(field) not in form.known]
                    queue[:0] = [dict(way='%s 보낸 뒤' % (quoted(form.label, 60) + ' 버튼으로' if form.label else 'Enter로'), fields=group,
                                      opened=lambda form=form: (form.fresh(), form.send('예시 값을 보낸 뒤'))) for group in grouped(later)]
                    back(form, entry, controls)
                entry.pop('held', None)
                if not entry['stuck']:
                    unusual(form, entry, base, share - 8, budget)
                stretch(form, entry, done, capture)
            except Stuck:
                result['notes'].append('입력: %s 입력 칸이 사라지거나 다시 나타나지 않아 %s 양식의 확인을 끝내지 못했습니다.' % (job['way'] or '적는 동안', quoted(entry['send'] or fields[0]['label'], 60)))
            finally:
                entry.pop('held', None)
                name, width, height, mobile = b.VIEWPORTS[0]
                if not result['problems']:
                    page.call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=mobile)
    except TimeoutError:
        result['problems'].append('입력하거나 보내는 중에 페이지가 응답하지 않습니다.')
    finally:
        page.close()
    for key in ('problems', 'notes'):
        unique = list(dict.fromkeys(result[key]))
        result[key] = unique[:b.MAX_NOTES] + (['입력 확인 외 %d건' % (len(unique) - b.MAX_NOTES)] if len(unique) > b.MAX_NOTES else [])
    return result


def tried(item):
    """The unusual values of one field on one line."""
    parts = []
    for attempt in item['tries']:
        value = shown(attempt['value']) + ('(칸에는 %s)' % shown(attempt['held']) if attempt['held'] else '')
        parts.append('%s %s' % (value, dict(refused='막음(%s)' % attempt['text'], accepted='받음').get(attempt['verdict'], '→ ' + attempt['text'])))
    return ' · '.join(parts) + ({True: ' · 고치면 안내가 사라짐', False: ' · 고쳐도 다시 보내기 전에는 안내가 남음'}.get(item['cleared'], ''))


def entered(item):
    """What one ordinary value did."""
    parts = [] if item['held'] == item['typed'] else ['칸에는 %s' % quoted(item['held'] or '', 60)]
    if item['new']:
        parts.append('화면에 새로 보임: ' + ', '.join(quoted(line, 60) for line in item['new']))
    if item['middle']:
        parts.append('%s의 앞 두 글자 뒤에 9를 넣으면 %s, 커서는 %s' % (quoted(item['middle']['start']), quoted(item['middle']['value']), '넣은 글자 바로 뒤' if item['middle']['after'] else '다른 자리로 튐'))
    return ' · '.join(parts) or '칸 밖의 글자는 바뀌지 않음'


def describe(page):
    """The lines the AI and the log receive for one page."""
    typing, lines = page.get('typing'), []
    if not typing:
        return lines
    for form in typing['forms']:
        lines.append('  입력: %s칸 %d개에 예시 값을 적고 %s 보냈습니다.%s' % (form['way'] + ' 나타난 양식의 ' if form.get('way') else '', len(form['fields']), quoted(form['send'], 60) + ' 버튼으로' if form['send'] else 'Enter로', ' 적지 않은 칸 %d개.' % form['skipped'] if form['skipped'] else ''))
        for item in form['fields']:
            lines.append('    %s ← %s: %s (type=%s%s, 글자 %gpx)' % (quoted(item['label'], 60), quoted(item['typed'] or ''), entered(item), item['type'], ', inputmode=' + item['mode'] if item['mode'] else '', item['size']))
        lines.append('    보낸 결과: ' + form['result'] + (' · 브라우저 저장소에 남은 항목: ' + ', '.join(form['stored']) if form['stored'] else ''))
        if form['stuck']:
            lines.append('    예시 값이 받아들여지지 않아 다른 값은 시험하지 않았습니다.')
        if form['back']:
            lines.append('    보낸 뒤 %s 버튼 → 입력 칸으로 돌아감, 적은 값 %s' % (quoted(form['back']['label'], 60), '모두 유지' if form['back']['kept'] else '일부 또는 전부 달라짐'))
        lines += ['    %s에 다른 값: %s' % (quoted(item['label'], 60), tried(item)) for item in form['probes']]
        if form['left']:
            lines.append('    제한 때문에 시험하지 않은 값 %d개' % form['left'])
        if form['long']:
            lines.append('    긴 글과 태그 %s: %s, %s' % (TAG, 'HTML로 처리됨' if form['long']['tag'] else '글자 그대로 표시', ', '.join('%s %s' % (b.LABEL[size['viewport']], '%dpx 넘침' % size['over'] if size['over'] else '넘침 없음') for size in form['long']['sizes'])))
        lines += ['    캡처(%s): %s' % (shot['what'], shot['name']) for shot in form['shots']]
    if typing['left']:
        lines.append('  입력: 제한 때문에 적지 않은 칸 %d개' % typing['left'])
    if typing.get('openers_left'):
        lines.append('  입력: 제한 때문에 새 칸이 나오는지 눌러 보지 않은 요소 %d개' % typing['openers_left'])
    return lines


# Keep the element and all strings in Chrome. Recheck focus and eligibility before
# every CDP edit, since focus/input handlers can replace or lock the field.
IME_READY = r'''(()=>{
const sensitive=/pass(?:word|code|wd)?|pwd|secret|token|api[\s_-]*(?:key|키(?!워드))|(?:개인|접근|액세스)[\s_-]*키(?!워드|보드)|(?:복구|백업)[\s_-]*코드|(?:private|access)[\s_-]*key|backup[\s_-]*code|auth(?:entic|oriz|oris|code|key|token|[\W_]|$)|credential|otp|one[\s_-]*time|verif|security|captcha|recovery|seed[ _-]?phrase|two[ _-]?factor|2fa|pin(?:\b|[_0-9]|code)|cvv|cvc|(?:debit|payment|credit)|card[\s_-]*(?:num|no|holder|exp|code|pin|cvc|cvv|\d)|\bcard$|cc[-_ ]|account|bank|iban|ssn|licen[cs]e|면허|phone|mobile|tel\b|e-?mail|login|user[ _-]?name|비밀|비번|암호|인증|보안|토큰|일회용|핀번호|주민|신분|여권|신용카드|체크카드|카드\s*(?:번호|소유|명의|유효|비밀|$)|계좌|전화|휴대|연락처|생년|결제|메일|로그인|아이디/i;
function safe(e){
 if((e.tagName==='INPUT'&&!/^(text|search|)$/i.test(e.getAttribute('type')||''))||!['text','search','textarea'].includes(e.type)||!['','text','search'].includes(e.inputMode)||
    e.maxLength===0||e.readOnly||e.closest(':disabled,[inert],[hidden],[aria-disabled=true i],[aria-readonly=true i],[aria-hidden=true i]')||
    !e.checkVisibility({opacityProperty:true,visibilityProperty:true,checkOpacity:true,checkVisibilityCSS:true}))return false;
 const style=getComputedStyle(e),r=e.getBoundingClientRect();
 if(style.webkitTextSecurity && style.webkitTextSecurity!=='none')return false;
 if(r.width<=0||r.height<=0||document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)!==e)return false;
 const attr=k=>e.getAttribute(k)||'';
 const refs=(attr('aria-labelledby')+' '+attr('aria-describedby')).split(/\s+/).map(id=>document.getElementById(id)?.textContent);
 const hints=[e.id,e.name,e.placeholder,e.title,attr('data-testid'),attr('aria-label'),...refs,...Array.from(e.labels||[],l=>l.textContent)];
 return /^(on|off|)$/i.test(attr('autocomplete'))&&!hints.some(s=>sensitive.test(s||''));
}
const e=Array.from(document.querySelectorAll('input,textarea')).find(el=>el.value===''&&safe(el));
if(!e)return false;
e.focus({preventScroll:true});
const active=()=>e.isConnected&&document.activeElement===e&&safe(e);
if(!active()||e.value!=='')return false;
const counts={compositionstart:0,compositionupdate:0,compositionend:0,composingInputs:0};
for(const name of ['compositionstart','compositionupdate','compositionend','input']){
 window.addEventListener(name,event=>{
   // CDP insertText can finish the composition with an untrusted end event.
   if(event.target!==e||(!event.isTrusted&&name!=='compositionend'))return;
   if(name!=='input')counts[name]++;
   else if(event.isComposing)counts.composingInputs++;
 },true);
}
window.__kanbanIme=expected=>({...counts,active:active(),matches:e.isConnected&&e.value===expected});
return true;
})()'''

IME_PREPARE = """window.addEventListener('submit',event=>event.preventDefault(),true);
HTMLFormElement.prototype.submit=function(){};"""


def observe_ime(call, drain):
    def evaluate(script):
        reply = call('Runtime.evaluate', expression=script, returnByValue=True)
        return reply['result']['value']

    if evaluate(IME_READY) is not True:
        return dict(status='no_target')
    matches = []
    for text in ('ㅎ', '하', '한'):
        call('Input.imeSetComposition', text=text, selectionStart=1, selectionEnd=1)
        drain(.05)
        state = evaluate('window.__kanbanIme(%s)' % json.dumps(text))
        matches.append(state['matches'] is True)
        if state['active'] is not True:
            result = dict(status='interrupted', steps=matches)
            break
    else:
        call('Input.insertText', text='한')
        drain(.2)
        state = evaluate('window.__kanbanIme(%s)' % json.dumps('한'))
        result = dict(status='observed', steps=matches, committed=state['matches'] is True)
    for name in ('compositionstart', 'compositionupdate', 'compositionend', 'composingInputs'):
        count = state.get(name, 0)
        if type(count) is not int or count < 0:
            raise ValueError
        result[name] = count
    return result


def ime(browser, url, deadline):
    """Use a disposable storage context and reserve time for its cleanup."""
    if deadline - time.monotonic() < 2:
        return dict(status='budget')
    end = min(deadline, time.monotonic() + 5)
    context = session = None

    def remaining():
        left = end - time.monotonic() - .4
        if left <= 0:
            raise TimeoutError
        return left

    def call(method, **params):
        return browser.call(method, session, seconds=remaining(), **params)

    def drain(seconds):
        if remaining() < seconds:
            raise TimeoutError
        browser.drain(seconds)

    try:
        context = call('Target.createBrowserContext', disposeOnDetach=True)['browserContextId']
        tab = call('Target.createTarget', url='about:blank', browserContextId=context)['targetId']
        session = call('Target.attachToTarget', targetId=tab, flatten=True)['sessionId']
        call('Page.enable')
        _, width, height, mobile = b.VIEWPORTS[0]
        call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=mobile)
        call('Emulation.setFocusEmulationEnabled', enabled=True)
        call('Page.addScriptToEvaluateOnNewDocument', source=IME_PREPARE)
        browser.events = []
        navigation = call('Page.navigate', url=url)
        if navigation.get('errorText'):
            return dict(status='error')
        if not browser.wait('Page.loadEventFired', remaining()):
            raise TimeoutError
        drain(.6)
        return observe_ime(call, drain)
    finally:
        if context:
            try:
                browser.call('Target.disposeBrowserContext', browserContextId=context, seconds=max(.01, end - time.monotonic()))
            except Exception:
                # disposeOnDetach also releases it when the check closes Chrome.
                pass


def describe_ime(item):
    prefix = '  한글 조합(CDP 모의 시험, 실제 OS 한글 자판 제외): '
    if item['status'] == 'interrupted':
        prefix += '중단(입력 대상 변경), '
    elif item['status'] != 'observed':
        return prefix + dict(no_target='미실행(적합한 빈 칸 없음)', budget='미실행(시간 부족)',
                             skipped='미실행(기존 검사 문제)',
                             timeout='확인 미완료(시간 초과)', error='확인 미완료(실행 오류)')[item['status']]
    if 'compositionstart' not in item:
        return prefix.rstrip(', ')
    return prefix + ('시작 %d회, 갱신 %d회, 끝 %d회, 조합 중 입력 %d회, 단계별 값 %s, 확정값 %s (관찰용)' %
                     (item['compositionstart'], item['compositionupdate'], item['compositionend'], item['composingInputs'],
                      ' → '.join('일치' if match else '불일치' for match in item['steps']),
                      '미실행' if 'committed' not in item else '일치' if item['committed'] else '불일치'))

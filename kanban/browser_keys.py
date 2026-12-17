"""Use a page with the keyboard only, and open it with reduced motion, in the check's own Chrome.

Runs after the presses (browser_clicks), on the same sandboxed Chrome and with real key events. What is seen is
compared as images: a focus ring counts when the picture around the control changes, whatever CSS draws it.

A script error or a freeze after a key is a problem, as after a press. Everything else is written down.
"""
import json
import time

from . import browser_check as b
from .browser_clicks import COMMON, CONTROLS, Page, outcome, quoted

MAX_STOPS = 40       # Tab stops followed on one page
MAX_ACTIONS = 12     # controls operated on one page
MAX_INNER = 8        # Tab presses inside one element, such as the parts of a date field
SECONDS = 45         # for one page
KIND = dict(button='버튼', tab='탭', check='선택 칸', select='목록', fold='접기', link='링크', field='입력란', frame='안쪽 페이지', other='요소')
KEYS = dict(Tab=('Tab', 9, ''), Enter=('Enter', 13, '\r'), Space=(' ', 32, ' '), Escape=('Escape', 27, ''), Backspace=('Backspace', 8, ''),
            ArrowRight=('ArrowRight', 39, ''), ArrowLeft=('ArrowLeft', 37, ''))
NAMES = dict(ArrowRight='오른쪽 방향키', ArrowLeft='왼쪽 방향키', Escape='Esc')
QUIET = '눈에 띄는 반응 없음'

# The caret blinks and is not the page's own focus style. A constructed sheet also works under a strict CSP.
STILL = '(()=>{const s=new CSSStyleSheet();s.replaceSync("*{caret-color:transparent!important}");document.adoptedStyleSheets=[...document.adoptedStyleSheets,s];})()'

# The focused element, where to look at it, and whether something lies over it.
FOCUS = '(()=>{' + COMMON + r'''
let e=document.activeElement;if(!e||e===document.body||e===document.documentElement)return null;
const host=e;while(e.shadowRoot?.activeElement)e=e.shadowRoot.activeElement;
const role=e.getAttribute('role')||'',shown=[e,...(e.labels||[])].map(n=>n.getBoundingClientRect()).filter(r=>r.width>0&&r.height>0);
const box=shown.length?{left:Math.min(...shown.map(r=>r.left)),top:Math.min(...shown.map(r=>r.top)),right:Math.max(...shown.map(r=>r.right)),bottom:Math.max(...shown.map(r=>r.bottom))}:null;
const main=shown.sort((p,q)=>q.width*q.height-p.width*p.height)[0],x=main?main.left+main.width/2:-1,y=main?main.top+main.height/2:-1,inside=x>=0&&y>=0&&x<innerWidth&&y<innerHeight;
const top=inside?host.getRootNode().elementFromPoint(x,y):null,mine=!top||[host,...(host.labels||[])].some(n=>n===top||n.contains(top)||top.contains(n));
(window.__kanbanCheck.reached??=new Set()).add(host);
return {key:path(host),label:text(e),kind:e.tagName==='IFRAME'?'frame':toggles(e)||/^(switch|checkbox|radio)$/.test(role)?'check':role==='tab'?'tab':e.tagName==='SELECT'?'select':e.tagName==='SUMMARY'?'fold':e.tagName==='TEXTAREA'||e.isContentEditable||(e.tagName==='INPUT'&&!/^(button|submit|reset|image)$/.test(e.type))?'field':e.tagName==='A'&&role!=='button'?'link':e.tagName==='BUTTON'||e.tagName==='INPUT'||role==='button'?'button':'other',
native:/^(BUTTON|SUMMARY|SELECT|INPUT|TEXTAREA|IFRAME)$/.test(e.tagName)||(e.tagName==='A'&&e.hasAttribute('href')),
arrows:(e.tagName==='INPUT'&&/^(radio|range)$/.test(e.type))||/^(radio|tab|slider)$/.test(role),leaves:e.tagName==='A'&&e.hasAttribute('href')&&!e.getAttribute('href').startsWith('#'),
value:e.type==='range'?e.value:e.getAttribute('aria-valuenow'),
box,view:[scrollX,scrollY],hidden:!inside||!box?'화면 밖':mine?'':top.tagName.toLowerCase()+(top.id?'#'+top.id:'')};})()'''

# Controls a mouse can press that Tab never reached. Radios, tabs and menu items may be arrow-key stops of a group.
MISSED = '(list=>{' + COMMON + r'''
const reached=[...(window.__kanbanCheck.reached||[])],group=e=>e.type==='radio'?'radio:'+e.name:e.closest('[role=tablist],[role=radiogroup],[role=menu],[role=menubar],[role=toolbar],[role=listbox]');
const groups=new Set(reached.map(group).filter(Boolean));
return list.filter(i=>{let e=document.querySelector(i.key);if(!e||!seen(e))return false;if(e.tagName==='LABEL'&&e.control)e=e.control;
return !(e.type==='radio'&&groups.has(group(e)))&&!groups.has(e.type==='radio'?null:group(e))&&!reached.some(r=>r===e||r.contains(e)||e.contains(r));}).map(i=>i.label);})(%s)'''

DIALOG = r'''(()=>{const open=[...document.querySelectorAll('dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true]')].filter(e=>e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&e.getBoundingClientRect().height>1);
return {open:open.length,inside:open.some(e=>e.contains(document.activeElement))};})()'''

# Installed before the page's own scripts: every CSS or scripted animation that lasts long enough to be seen.
MOTION = r'''(()=>{const found=new Map(),name=e=>e?e.tagName.toLowerCase()+(e.id?'#'+e.id:'')+(typeof e.className==='string'&&e.className.trim()?'.'+e.className.trim().split(/\s+/)[0]:''):'';
const look=()=>{for(const a of document.getAnimations()){const t=a.effect?.getComputedTiming();if(!t||!(t.duration>50))continue;const key=name(a.effect.target)+' '+(a.animationName||a.transitionProperty||'script');if(found.size<50)found.set(key,t.iterations===Infinity);}};
Object.defineProperty(window,'__kanbanMotion',{value:()=>{look();return [...found].map(([what,endless])=>({what:what.slice(0,120),endless}));}});
const tick=()=>{look();if(performance.now()<4000)requestAnimationFrame(tick);};requestAnimationFrame(tick);
for(const n of ['animationstart','transitionrun'])window.addEventListener(n,look,true);})()'''
VISIBLE = r'''(()=>{let n=0;const walk=document.createTreeWalker(document.body||document,NodeFilter.SHOW_TEXT);for(let t;(t=walk.nextNode());)if(t.data.trim()&&t.parentElement?.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}))n+=t.data.trim().length;return n;})()'''


def strike(page, name, shift=False):
    key, code, text = KEYS[name]
    common = dict(key=key, code=name, windowsVirtualKeyCode=code, nativeVirtualKeyCode=code, modifiers=8 if shift else 0)
    page.call('Input.dispatchKeyEvent', type='keyDown' if text else 'rawKeyDown', **common, **(dict(text=text, unmodifiedText=text) if text else {}))
    page.call('Input.dispatchKeyEvent', type='keyUp', **common)


def picture(page, stop):
    """The area around a control as Chrome paints it, at the scroll position it was reached at."""
    box, (left, top), pad = stop['box'], stop['view'], 24
    x, y = max(0, box['left'] - pad), max(0, box['top'] - pad)
    width, height = min(b.VIEWPORTS[0][1], box['right'] + pad) - x, min(b.VIEWPORTS[0][2], box['bottom'] + pad) - y
    if width < 2 or height < 2:
        return None
    return page.call('Page.captureScreenshot', format='png', clip=dict(x=x + left, y=y + top, width=width, height=height, scale=1))['data']


def walk(page, deadline, notes):
    """Follow Tab through the page, then back with Shift+Tab. Returns the stops and what the order showed."""
    page.run(STILL)
    controls, stops, pictures, seen, inner, ended = page.run(CONTROLS), [], [], set(), 0, False
    while len(stops) < MAX_STOPS and time.monotonic() < deadline:
        strike(page, 'Tab')
        page.browser.drain(.12)
        stop = page.run(FOCUS)
        if not stop or (stop['key'] in seen and stop['key'] != stops[-1]['key']):
            ended = True
            break
        if stop['key'] in seen:
            inner += 1
            if inner >= MAX_INNER and stop['kind'] != 'frame':
                notes.append('키보드: Tab을 눌러도 %s에서 벗어나지 못합니다.' % title(stop))
                break
            if inner >= MAX_STOPS:
                break
            continue
        inner = 0
        seen.add(stop['key'])
        stops.append(stop)
        pictures.append(picture(page, stop) if stop['box'] else None)
        if stop['hidden']:
            notes.append('키보드: 초점이 갔을 때 보이지 않는 요소: %s (%s)' % (title(stop), stop['hidden'] if stop['hidden'] == '화면 밖' else b.clip(stop['hidden'], 60) + '에 가려짐'))
    back = None
    if ended and stops:
        missed = page.run(MISSED % json.dumps(controls))
        if missed:
            notes.append('키보드: Tab으로 갈 수 없는 조작 요소 %d개: %s' % (len(missed), ', '.join(quoted(label, 40) for label in missed[:6])))
        page.run('document.activeElement?.blur()')
        order = []
        for _ in range(len(stops) + MAX_INNER * 2):
            if time.monotonic() > deadline:
                order = None
                break
            strike(page, 'Tab', shift=True)
            page.browser.drain(.03)
            at = page.run(FOCUS)
            if at and (not order or order[-1] != at['key']):
                order.append(at['key'])
            if at and at['key'] == stops[0]['key']:
                break
        back = None if order is None else order == [stop['key'] for stop in reversed(stops)]
    page.run('document.activeElement?.blur()')
    for stop, focused in zip(stops, pictures):
        stop['focus'] = None
        if focused is None or stop['hidden'] or time.monotonic() > deadline or stop['kind'] == 'frame':
            continue
        page.run('scrollTo({left:%d,top:%d,behavior:"instant"})' % tuple(stop['view']))
        page.browser.drain(.05)
        plain = picture(page, stop)
        # A picture that changes on its own, such as a running animation, proves nothing.
        stop['focus'] = False if plain == focused else True if plain == picture(page, stop) else None
    plain = [title(stop) for stop in stops if stop['focus'] is False]
    if plain:
        notes.append('키보드: 초점이 가도 모양이 바뀌지 않는 요소 %d개: %s' % (len(plain), ', '.join(plain[:6])))
    return stops, back, ended


def title(stop):
    return '%s %s' % (quoted(stop['label'], 60), KIND[stop['kind']])


def operate(page, stop, keys, result, own_server):
    """Press `keys` one after another on a focused control; one action per key."""
    actions = []
    if not page.run('(key=>{const e=document.querySelector(key);if(!e)return false;e.focus();return e===document.activeElement;})(%s)' % json.dumps(stop['key'])):
        return actions
    for name in keys:
        label, action = NAMES.get(name, name), dict(label=stop['label'], kind=stop['kind'], key=NAMES.get(name, name), result='')
        actions.append(action)
        before, start, dialogs = page.state(stop['key']), page.run(FOCUS), page.run(DIALOG)
        page.browser.events = []
        try:
            strike(page, name)
            page.settle()
            events, after = page.happened(), page.state(stop['key'])
        except TimeoutError:
            action['result'] = '누른 뒤 페이지가 응답하지 않음'
            result['problems'].append('키보드: %s에서 %s 누른 뒤 페이지가 응답하지 않습니다.' % (title(stop), label))
            raise
        for text in dict.fromkeys(events['errors']):
            if text in page.known:
                continue
            doubtful = page.external or events['external'] or (events['failed'] and not own_server)
            result['notes' if doubtful else 'problems'].append('키보드: %s에서 %s 누른 뒤 %s: %s' % (
                title(stop), label, '오류 (외부 주소 차단이나 서버 없음의 영향일 수 있음)' if doubtful else '처리되지 않은 스크립트 오류', text))
        if name.startswith('Arrow'):
            before['checked'] = after['checked'] = None   # the next choice of the group is what matters
        action['result'], _ = outcome({}, before, after, events, page.origin)
        if events['moved']:
            page.load()
            break
        now = page.run(FOCUS)
        moved = now and start and now['key'] != start['key']
        if name.startswith('Arrow') and now and (moved or now['value'] != (start or {}).get('value')):
            action['result'] = ' · '.join((['초점 이동: ' + title(now)] if moved else ['값 %s' % now['value']]) + ([action['result']] if '새로 보임' in action['result'] else []))
        opened = page.run(DIALOG)
        if opened['open'] > dialogs['open']:
            strike(page, 'Escape')
            page.settle()
            closed, home = page.run(DIALOG), page.run(FOCUS)
            action['result'] += ' · 대화상자 열림, 초점 %s, Esc로 %s' % ('안으로 이동' if opened['inside'] else '밖에 남음',
                '닫힘, 초점 %s' % ('되돌아옴' if home and home['key'] == stop['key'] else '되돌아오지 않음') if closed['open'] < opened['open'] else '닫히지 않음')
            if closed['open'] >= opened['open']:
                page.load()
                break
    return actions


def explore(browser, origin, path, own_server, clicks=(), seconds=SECONDS):
    """What a keyboard user meets on one page."""
    result, deadline = dict(stops=[], back=None, more=False, actions=[], actions_left=0, problems=[], notes=[]), time.monotonic() + seconds
    page = Page(browser, origin, path)
    try:
        stops, result['back'], ended = walk(page, deadline - seconds / 3, result['notes'])
        result['more'] = not ended
        result['stops'] = [dict(label=stop['label'], kind=stop['kind'], focus=stop['focus']) for stop in stops]
        page.load()
        worked = {click['label'] for click in clicks if click['result'] != QUIET and '가려' not in click['result']}
        for stop in stops:
            # Leaving links and text fields work by themselves; typing and submitting are not part of this check.
            if stop['leaves'] or stop['kind'] in ('field', 'select', 'frame', 'other') and not stop['arrows']:
                continue
            if len(result['actions']) >= MAX_ACTIONS or time.monotonic() > deadline:
                result['actions_left'] += 1
                continue
            keys = ['ArrowRight', 'ArrowLeft'] if stop['arrows'] else ['Space'] if stop['kind'] == 'check' else ['Enter']
            if not stop['native'] and not stop['arrows']:
                page.load()
                keys = ['Enter', 'Space'] if stop['kind'] != 'check' else keys
            actions = operate(page, stop, keys, result, own_server)
            if not actions:   # an earlier key took it away
                page.load()
                actions = operate(page, stop, keys, result, own_server)
            result['actions'] += actions
            if actions and not stop['native'] and not stop['arrows'] and stop['label'] in worked:
                silent = [action['key'] for action in actions if action['result'] == QUIET]
                if len(silent) == len(actions):
                    result['notes'].append('키보드: 마우스로는 동작하지만 %s에 반응이 없는 요소: %s' % ('·'.join(silent), title(stop)))
    except TimeoutError:
        if not result['problems']:
            result['problems'].append('키보드로 조작하는 중에 페이지가 응답하지 않습니다.')
    finally:
        page.close()
    return result


def motion(browser, origin, path):
    """What moves after opening the page, with the normal setting and with reduced motion."""
    found, pictures, shown, smooth = {}, {}, {}, False
    for name, value in (('normal', 'no-preference'), ('reduced', 'reduce')):
        page = Page(browser, origin, path, prepare=MOTION, media=value)
        try:
            page.run(STILL)
            browser.drain(1.5)
            found[name], shown[name] = page.run('__kanbanMotion()'), page.run(VISIBLE)
            pictures[name] = page.call('Page.captureScreenshot', seconds=20, format='png')['data']
            if name == 'reduced':
                smooth = page.run('getComputedStyle(document.documentElement).scrollBehavior') == 'smooth'
        finally:
            page.close()
    notes = []
    if found['reduced']:
        notes.append('움직임 줄이기 설정에서도 움직이는 요소 %d개: %s' % (len(found['reduced']), ', '.join(item['what'] for item in found['reduced'][:5])))
    if smooth:
        notes.append('움직임 줄이기 설정에서도 부드러운 스크롤(scroll-behavior: smooth)이 켜져 있습니다.')
    if shown['reduced'] < shown['normal']:
        notes.append('움직임 줄이기 설정에서 보이지 않는 글자가 있습니다 (기본 %d자, 줄이기 %d자).' % (shown['normal'], shown['reduced']))
    return dict(normal=len(found['normal']), reduced=len(found['reduced']), same=pictures['normal'] == pictures['reduced']), notes


def describe(page):
    """The lines the AI and the log receive for one page."""
    lines, keys, moving = [], page.get('keyboard'), page.get('motion')
    if keys:
        stops = keys['stops']
        if not stops:
            lines.append('  키보드: Tab으로 갈 수 있는 요소가 없습니다.')
        else:
            ring = [stop for stop in stops if stop['focus']]
            unknown = [stop for stop in stops if stop['focus'] is None]
            lines.append('  키보드: 실제 Tab 키로 %d곳을 차례로 지나갔습니다.%s%s 초점 표시가 보인 곳 %d곳%s.' % (
                len(stops), ' 시간이나 개수 제한으로 끝까지 가지 않았습니다.' if keys['more'] else '',
                '' if keys['back'] is None else ' Shift+Tab은 같은 순서를 거꾸로 지나갔습니다.' if keys['back'] else ' Shift+Tab의 순서는 이와 달랐습니다.',
                len(ring), ', 판단하지 못한 곳 %d곳' % len(unknown) if unknown else ''))
            lines.append('    순서: ' + ' → '.join(title(stop) for stop in stops))
            lines += ['    %s에서 %s → %s' % (title(action), action['key'], action['result']) for action in keys['actions']]
            if keys['actions_left']:
                lines.append('    키를 눌러 보지 않은 조작 요소 %d개' % keys['actions_left'])
    if moving:
        lines.append('  움직임: ' + ('페이지를 연 뒤 움직이는 요소가 없었습니다.' if not moving['normal'] and not moving['reduced'] else
            '페이지를 연 뒤 움직인 요소는 기본 설정 %d개, 움직임 줄이기 설정 %d개입니다.' % (moving['normal'], moving['reduced']))
            + (' 두 설정의 최종 첫 화면은 같습니다.' if moving['same'] else ' 두 설정의 최종 첫 화면이 다릅니다.'))
    return lines

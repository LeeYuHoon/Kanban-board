"""Follow the links of a page to the project's other pages, and the way back, in the check's own Chrome.

Runs last, on the same sandboxed Chrome: each link is pressed with the mouse and then opened with Enter, every time
from a fresh page. Links that only show after a press the keyboard check found are followed from there. Addresses
outside the project are listed and never opened.

The check cannot know where a link should lead, so it writes down where it did. A dead link is a note as well: the
page may belong to a part of the project that this check does not serve.
"""
import json
import time

from . import browser_check as b
from .browser_clicks import COMMON, Page, pressed, quoted
from .browser_keys import strike

MAX_LINKS = 10       # followed on one page
MAX_ALIKE = 4        # of links that repeat, such as one per table row
SECONDS = 45         # for one page

LINKS = '(()=>{' + COMMON + r'''
const here=location.href.split('#')[0];
return [...document.querySelectorAll('a[href],area[href]')].filter(e=>seen(e)&&!e.closest('[inert]')&&!/^(javascript|data|blob):/i.test(e.href)&&e.href.split('#')[0]!==here).slice(0,200)
.map(e=>{const key=path(e),own=key.slice(key.lastIndexOf('>'));return {key,group:key.slice(0,-own.length).replace(/:nth-of-type\(\d+\)/g,'')+own,label:text(e),url:e.href};});})()'''
WHERE = '(()=>{' + COMMON + r'''return [location.href,document.readyState,document.title.slice(0,120),[...document.querySelectorAll('h1')].filter(seen)[0]?.innerText.trim().replace(/\s+/g,' ').slice(0,120)||''];})()'''
FOCUSED = '(key=>{const e=document.querySelector(key);e?.focus();return !!e&&e===document.activeElement;})(%s)'


def where(page):
    """Where the tab is once the page there has loaded: address, title and main heading."""
    for _ in range(20):
        try:
            href, ready, title, heading = page.run(WHERE)
            if ready == 'complete':
                return href, title, heading
        except ValueError as exc:   # the page is being replaced right now
            if isinstance(exc, b.Environment):
                raise
        page.browser.drain(.2)
    raise TimeoutError


def start(page, way):
    page.load()
    if way:
        page.press(way['key'])


def follow(page, link, origin, home, notes):
    """Press one link, look where it led, come back by a link there, and open it once more with Enter."""
    way, name = link['way'], quoted(link['label'], 60)
    item = dict(label=link['label'], url=b.clip(link['url'].replace(origin, ''), 160), way=pressed(way) if way else '', to=None, title='', heading='', window=False, enter=None, back=None)
    start(page, way)
    aim = page.press(link['key'])
    if not aim or not aim['hit']:
        notes.append('링크: %s %s' % (name, '다른 요소(%s)에 가려 누를 수 없습니다.' % b.clip(aim['cover'], 60) if aim else '다시 연 화면에서 찾지 못했습니다.'))
        return item
    events, (href, title, heading) = page.happened(), where(page)
    item['window'] = bool(events['windows'])
    if href == home:
        return item
    item.update(to=b.clip(href.replace(origin, ''), 160), title=title, heading=heading)
    failed = [status for kind, status in events['status'] if kind == 'Document']
    if failed:
        item['status'] = failed[0]
        notes.append('링크: %s → %s 페이지가 열리지 않습니다 (HTTP %d).' % (name, item['to'], failed[0]))
    elif events['errors']:
        notes.append('링크: %s → %s 화면에서 스크립트 오류%s: %s' % (name, item['to'], ' (외부 주소 차단의 영향일 수 있음)' if events['external'] else '', events['errors'][0]))
    back = None if failed else next((found for found in page.run(LINKS) if found['url'].split('#')[0] == home.split('#')[0]), None)
    if back:
        aim = page.press(back['key'])
        item['back'] = dict(label=back['label'], ok=bool(aim and aim['hit']) and where(page)[0].split('#')[0] == home.split('#')[0])
    start(page, way)
    if page.run(FOCUSED % json.dumps(link['key'])):
        page.browser.events = []
        strike(page, 'Enter')
        page.settle()
        item['enter'] = where(page)[0] == href
    return item


def explore(browser, origin, path, views=(), seconds=SECONDS):
    """The links of one page. Returns what each did, the outside ones, and how many were not followed."""
    result, deadline, page = dict(items=[], outside=[], left=0, notes=[]), time.monotonic() + seconds, Page(browser, origin, path)
    try:
        home, queue, known = page.run('location.href'), [], set()
        for way in (None, *views):
            if way:
                if time.monotonic() > deadline - seconds / 2:
                    break
                start(page, way)
            for link in page.run(LINKS):
                if (link['url'], link['label']) not in known:
                    known.add((link['url'], link['label']))
                    queue.append(dict(link, way=way))
        result['outside'] = list(dict.fromkeys(b.clip(link['label'], 60) for link in queue if not link['url'].startswith(origin + '/')))[:20]
        alike = {}
        for link in queue:
            if not link['url'].startswith(origin + '/'):
                continue
            alike[link['group']] = alike.get(link['group'], 0) + 1
            if len(result['items']) >= MAX_LINKS or alike[link['group']] > MAX_ALIKE or time.monotonic() > deadline:
                result['left'] += 1
                continue
            try:
                result['items'].append(follow(page, link, origin, home, result['notes']))
            except TimeoutError:
                result['notes'].append('링크: %s 누른 뒤 옮겨 간 화면이 응답하지 않습니다.' % quoted(link['label'], 60))
                result['left'] += 1
                page.close()
                page = Page(browser, origin, path)
    finally:
        page.close()
    result['notes'] = list(dict.fromkeys(result['notes']))[:b.MAX_NOTES]
    return result


def moved(item):
    """What one link did, on one line."""
    if item.get('status'):
        return '%s 열리지 않음 (HTTP %d)' % (item['to'], item['status'])
    if item['window']:
        return '새 창으로 열림: ' + item['url']
    if not item['to']:
        return '화면이 옮겨 가지 않음'
    parts = ['같은 탭에서 %s 열림%s' % (item['to'], ' (%s)' % ', '.join(what + ' ' + quoted(text, 60) for what, text in (('제목', item['title']), ('큰 제목', item['heading'])) if text) if item['title'] or item['heading'] else '')]
    if item['enter'] is not None:
        parts.append('Enter로도 같은 곳으로 감' if item['enter'] else 'Enter로는 같은 곳으로 가지 않음')
    if item['back']:
        parts.append('그 화면의 %s 링크로 %s' % (quoted(item['back']['label'], 60), '돌아옴' if item['back']['ok'] else '돌아오지 못함'))
    return ' · '.join(parts)


def describe(page):
    """The lines the AI and the log receive for one page."""
    links, lines = page.get('links'), []
    if not links:
        return lines
    if links['items']:
        lines.append('  링크: 다른 화면으로 가는 링크 %d개를 새로 연 화면에서 하나씩 눌렀습니다.' % len(links['items']))
        lines += ['    %s%s → %s' % (item['way'] + ' 나타난 ' if item['way'] else '', quoted(item['label'], 60), moved(item)) for item in links['items']]
    if links['outside']:
        lines.append('  링크: 프로젝트 밖의 주소라 누르지 않은 것: ' + ', '.join(quoted(label, 40) for label in links['outside']))
    if links['left']:
        lines.append('  링크: 제한 때문에 눌러 보지 않은 것 %d개' % links['left'])
    return lines

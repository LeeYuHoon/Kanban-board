"""The browser check with the really installed Chrome. No model is called."""
import http.server
from pathlib import Path
import subprocess
import sys
import threading
import unittest
import uuid
from unittest.mock import patch

import tests.test_executions as fixture
from kanban import browser_check as b, collaboration as c, execution_worker, executions as r, workflows as w, workspace_overview
from kanban.workspace_artifacts import capture
import tests.test_workflows as flows

HEAD = '<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>%s</title>'
AUTO = dict(paths=[], command=None)


class ConfigTests(unittest.TestCase):
    def test_settings_are_validated(self):
        self.assertIsNone(b.config(None))
        self.assertEqual(b.config(dict(paths=['/a', '/a', '/b?x=1#y'], command=None))['paths'], ['/a', '/b?x=1#y'])
        self.assertEqual(b.config(dict(paths=[], command=['python3', 'app.py', '{port}']))['command'][0], 'python3')
        self.assertEqual(b.config(dict(paths=[], command=None, clicks=True)), AUTO, 'on is the default, so saved settings keep their shape')
        self.assertEqual(b.config(dict(paths=[], command=None, clicks=False)), dict(AUTO, clicks=False))
        for bad in ({}, dict(paths=[]), dict(paths='/', command=None), dict(paths=['index.html'], command=None), dict(paths=['//evil.example'], command=None),
                    dict(paths=['http://evil.example/'], command=None), dict(paths=['/a b'], command=None), dict(paths=['/'] * 6, command=None), dict(paths=[3], command=None),
                    dict(paths=[], command=['rm', '-rf']), dict(paths=[], command=[]), dict(paths=[], command=['gradle', 'run']), dict(paths=[], command=None, x=1), dict(paths=[], command=None, clicks='no')):
            with self.assertRaises(ValueError, msg=str(bad)):
                b.config(bad)

    def test_only_capture_names_can_be_read(self):
        store = type('S', (), dict(path=Path('/nonexistent/x.sqlite3')))
        for name in ('../report.json', 'report.json', '0-mobile.jpg/../../x', '', None):
            with self.assertRaises(ValueError):
                b.shot(store, 'a' * 32, name)


@unittest.skipUnless(b.chrome(), 'Chrome is not installed')
class BrowserTests(unittest.TestCase):
    task = fixture.ExecutionTests.task
    flow = flows.WorkflowTests.flow
    complete_flow = flows.WorkflowTests.complete_flow

    def setUp(self):
        fixture.ExecutionTests.setUp(self)
        for name in ('claude', 'codex'):
            (self.bin / name).write_text('#!' + sys.executable + '\n' + flows.FLOW_FAKE)
        (self.project / 'app.py').write_text('ANSWER=0\n')
        (self.project / 'test_app.py').write_text('import unittest\nfrom app import ANSWER\nclass Check(unittest.TestCase):\n def test_answer(self): self.assertEqual(ANSWER,42)\n')
        r.git(self.project, 'add', '.')
        r.git(self.project, 'commit', '-m', 'fixture')
        self.engine = w.Engine(self.store, self.manager)
        self.addCleanup(self.engine.stop)

    def site(self, **files):
        folder = self.root / ('site-' + uuid.uuid4().hex[:6])
        folder.mkdir()
        r.git(folder, 'init')
        for name, text in files.items():
            path = folder / name.replace('__', '/').replace('_html', '.html')
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
        return folder

    def check(self, folder, settings=AUTO, keys=False):
        self.out = self.root / ('out-' + uuid.uuid4().hex[:6])
        if keys:
            return b.check(folder, None, b.config(settings), self.out)
        with patch.object(b, 'keys'), patch.object(b, 'typing'), patch.object(b, 'links'):   # several seconds a page; the keyboard tests and the flow tests run it
            return b.check(folder, None, b.config(settings), self.out)

    def test_a_good_page_passes_with_captures_at_both_sizes(self):
        folder = self.site(index_html=HEAD % '정상' + '<h1>안녕하세요</h1><script>setTimeout(()=>document.body.append("늦게 추가"),300)</script>', sub__page_html=HEAD % '둘' + '<p>둘째</p>')
        before = capture(folder)
        report = self.check(folder)
        self.assertTrue(report['passed'], report)
        self.assertEqual([(p['path'], p['viewport'], p['problems'], p['notes']) for p in report['pages']],
                         [('/index.html', 'desktop', [], []), ('/index.html', 'mobile', [], []), ('/sub/page.html', 'desktop', [], []), ('/sub/page.html', 'mobile', [], [])])
        self.assertEqual(report['pages'][0]['title'], '정상')
        for page in report['pages']:
            self.assertEqual((self.out / page['screenshot']).read_bytes()[:3], b'\xff\xd8\xff')
        self.assertEqual(capture(folder), before, 'the work copy is untouched')

    def test_certain_breakage_fails_and_the_rest_is_noted(self):
        broken = self.check(self.site(index_html=HEAD % 'x' + '<p>글</p><script>missing.call()</script>'))
        self.assertFalse(broken['passed'])
        self.assertIn('missing is not defined', broken['pages'][0]['problems'][0])
        self.assertIn('/index.html:1', broken['pages'][0]['problems'][0])
        self.assertIn('비어 있습니다', self.check(self.site(index_html=HEAD % 'x'))['pages'][0]['problems'][0])
        self.assertIn('404', self.check(self.site(index_html='x'), dict(paths=['/none.html'], command=None))['pages'][0]['problems'][0])
        noted = self.check(self.site(index_html='<!doctype html><meta charset="utf-8"><title>x</title><body style="margin:0"><div id="wide" style="width:3000px">넓음</div><img src="none.png"><script>console.error("살펴볼 것");alert("안녕")</script>'))
        self.assertTrue(noted['passed'], noted)
        notes = '\n'.join(noted['pages'][0]['notes'])
        for expected in ('가로로 1560px', 'div#wide', 'none.png', '콘솔 오류: 살펴볼 것', '대화상자'):
            self.assertIn(expected, notes)
        self.assertIn('viewport', '\n'.join(noted['pages'][1]['notes']))

    def test_measured_widths_always_reach_the_reviewers(self):
        wide = '<style>body{margin:0}</style><div style="width:calc(100vw + %dpx)">글</div>'
        for extra in (0, 1, 20):   # Chrome zooms a wider phone page out and may then round 1px up (30 is told as 31)
            report = self.check(self.site(index_html=HEAD % 'x' + wide % extra), dict(AUTO, clicks=False))
            self.assertEqual([page['measured'] for page in report['pages']], [dict(screen=1440, content=1440 + extra), dict(screen=390, content=390 + extra)])
            self.assertEqual([any('가로로' in note for note in page['notes']) for page in report['pages']], [extra > 1] * 2, '1px is told as a number, not raised as a note')
            text = b.describe(report)
            self.assertIn('가로 폭(잰 값): 화면 1440px, 내용 %dpx, 넘침 %dpx' % (1440 + extra, extra), text)
            self.assertIn('가로 폭(잰 값): 화면 390px, 내용 %dpx, 넘침 %dpx' % (390 + extra, extra), text)
        with patch.object(b, 'current', return_value=dict(report, run_id='a' * 32)):
            self.assertIn('이 숫자로 판단', b.context(self.store, {}))
        for page in report['pages']:
            del page['measured']   # a report saved before the widths were kept
        with patch.object(b, 'current', return_value=dict(report, run_id='a' * 32)):
            self.assertNotIn('잰 값', b.context(self.store, {}))

    def test_frozen_page_is_reported_instead_of_hanging(self):
        real = b.Chrome.call

        def quick(browser, method, session=None, seconds=20, **params):
            return real(browser, method, session, min(seconds, 2), **params)
        with patch.object(b.Chrome, 'call', quick), patch.object(b, 'VIEWPORTS', b.VIEWPORTS[:1]):
            report = self.check(self.site(index_html=HEAD % 'x' + '<p>글</p><script>setTimeout(()=>{for(;;);},0)</script>'))
        self.assertFalse(report['passed'])
        self.assertIn('응답하지 않아', report['pages'][0]['problems'][0])

    def test_content_hidden_inside_a_box_is_noted(self):
        rows = ''.join('<p style="height:40px;margin:0">행 %d</p>' % i for i in range(1, 6))
        box = '<div class="%s" style="width:300px;height:120px;%s">%s</div>'
        page = (HEAD % 'x' + box % ('scroll', 'overflow:auto', rows) + box % ('cut', 'overflow:hidden', rows) + box % ('open', '', rows)
                + '<div class="wide" style="width:200px;overflow-x:auto"><div style="width:600px;display:flex"><span style="width:400px">왼쪽</span><span>오른쪽 열</span></div></div>')
        desktop, mobile = self.check(self.site(index_html=page))['pages']
        self.assertEqual(desktop['problems'] + mobile['problems'], [], 'hidden content is a note, never a failure')
        notes = [n for n in desktop['notes'] if '가려져' in n]
        self.assertEqual(len(notes), 3, notes)
        self.assertIn('안쪽 스크롤 영역 div.scroll에 80px가 가려져 캡처에 보이지 않습니다: “행 4”부터.', notes[0])
        self.assertIn('넘침을 자르는 영역 div.cut에 80px', notes[1])
        self.assertIn('“오른쪽 열”부터', notes[2])
        self.assertFalse([n for n in mobile['notes'] if 'div.wide' in n], 'sideways scrolling is the normal way to show a table on a phone')

    def test_deliberately_hidden_content_is_not_noted(self):
        line = 'style="width:200px;overflow:hidden;%s"'
        page = (HEAD % 'x' + '<h1>제목</h1><div ' + line % 'white-space:nowrap;text-overflow:ellipsis' + '>' + '긴 글 ' * 60 + '</div>'
                '<div ' + line % 'display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2' + '>' + '긴 글 ' * 60 + '</div>'
                '<div ' + line % 'height:0' + '>접힌 내용</div><span style="position:absolute;width:1px;height:1px;overflow:hidden">화면 낭독기용 안내 문구</span>'
                '<details><summary>더 보기</summary><div style="height:30px;overflow:auto"><p style="height:200px">가</p><p>나</p></div></details>'
                '<textarea style="height:30px">' + '줄\n' * 30 + '</textarea>'
                '<div style="width:200px;height:60px;overflow:hidden"><p>보임</p><div style="height:300px;background:#eee"></div></div>')
        for shown in self.check(self.site(index_html=page), dict(AUTO, clicks=False))['pages']:
            self.assertEqual(shown['notes'], [])

    def pressed(self, body, settings=AUTO, **files):
        report = self.check(self.site(index_html=HEAD % 'x' + body, **files), settings)
        page = report['pages'][0]
        return report, page, {click['label']: click['result'] for click in page['clicks']}

    def test_clipboard_denial_shows_fallback_and_does_not_replace_success(self):
        report, page, done = self.pressed("""
<button onclick="navigator.clipboard.writeText('demo').then(()=>msg.textContent='완료').catch(e=>msg.textContent=e.name+' 직접 복사')">복사</button>
<p id=msg role=status></p>""")
        self.assertTrue(report['passed'], report)
        self.assertIn('완료',done['복사'])
        self.assertIn('NotAllowedError 직접 복사',page['clicks'][0]['clipboard_denied'])
        self.assertNotIn('처리되지 않은 오류',done['복사'])

    def test_controls_are_pressed_and_their_effect_is_recorded(self):
        count = ['osascript', '-l', 'JavaScript', '-e', 'ObjC.import("AppKit"); $.NSPasteboard.generalPasteboard.changeCount']
        clipboard = subprocess.run(count, capture_output=True).stdout
        report, page, done = self.pressed("""
<button onclick="navigator.clipboard.writeText('가\\t나\\n다\\t라')">새 방식 복사</button>
<textarea id=t>옛 방식 내용</textarea><button onclick="t.select();document.execCommand('copy')">옛 방식 복사</button>
<button role=tab onclick="box.innerHTML='<p>둘째 탭</p><p>표</p><p>끝</p><button onclick=&quot;this.after(`안쪽 동작`)&quot;>안쪽</button>'">탭</button><div id=box>첫째 탭</div>
<button onclick="alert('저장됨')">알림</button><button onclick="confirm('지울까요?')||this.after('취소됨')">삭제</button>
<button disabled onclick="boom()">꺼진 버튼</button><button onclick="">빈 버튼</button>
<label><input type=checkbox>동의</label><select aria-label="정렬"><option>이름</option><option>날짜</option></select>
<details><summary>더 보기</summary><p>펼친 내용</p></details>
<form action="/other.html"><input required><button>보내기</button></form>
<button onclick="location.href='/other.html'">이동</button><button onclick="window.open('/other.html')">새 창</button><button onclick="print()">인쇄</button>
<button onclick="d.showModal()">창 열기</button><dialog id=d><p>창 내용</p></dialog><button onclick="this.after('마지막 동작')">마지막</button>""", other_html=HEAD % '다른' + '<p>다른 화면</p>')
        self.assertTrue(report['passed'], report)
        self.assertEqual(subprocess.run(count, capture_output=True).stdout, clipboard, "the user's clipboard is untouched")
        for label, text in {'새 방식 복사': '복사한 내용 2줄 × 2열(탭 구분): “가 | 나 ⏎ 다 | 라”', '옛 방식 복사': '“옛 방식 내용”', '탭': '새로 보임: “둘째 탭”', '안쪽': '안쪽 동작',
                            '알림': '알림 창 “저장됨”', '삭제': '확인 창 “지울까요?” (취소로 답함)', '빈 버튼': '눈에 띄는 반응 없음', '동의': '켜짐', '정렬': '“날짜” 선택', '더 보기': '펼친 내용',
                            '보내기': '필수 입력이 비어 있어', '이동': '이동: /other.html', '새 창': '새 창 열기: /other.html', '인쇄': '인쇄 창 열기', '창 열기': '창 내용', '마지막': '마지막 동작'}.items():
            self.assertIn(text, done.get(label, '(누르지 않음)'), label)
        self.assertIn('처리되지 않은 오류 감지',done['새 방식 복사'])
        self.assertNotIn('권한 거부',done['옛 방식 복사'])
        self.assertNotIn('꺼진 버튼', done)
        self.assertTrue(next(c for c in page['clicks'] if c['label'] == '마지막')['fresh'], 'the open dialog covered it, so the page was opened again')
        shots = [c['screenshot'] for c in page['clicks'] if c['screenshot']]
        self.assertEqual((self.out / shots[0]).read_bytes()[:3], b'\xff\xd8\xff')
        self.assertTrue(b.SHOT.fullmatch(shots[0]))
        self.assertNotIn('clicks', report['pages'][1])

    def test_breakage_after_a_press_fails_and_names_the_control(self):
        report, page, done = self.pressed('<button onclick="notThere()">저장</button><button onclick="this.after(`됨`)">다음</button><button onclick="for(;;);">멈춤</button>')
        self.assertFalse(report['passed'])
        self.assertEqual(len(page['problems']), 2, page['problems'])
        self.assertIn('“저장” 버튼 누른 뒤 처리되지 않은 스크립트 오류: ReferenceError: notThere', page['problems'][0])
        self.assertIn('“멈춤” 버튼 누른 뒤 페이지가 응답하지 않습니다', page['problems'][1])
        self.assertIn('새로 보임', done['다음'], 'one broken button does not stop the rest')
        self.assertIn('“저장” 버튼', b.describe(report))

    def test_what_a_press_cannot_prove_is_only_noted(self):
        rows = ''.join('<p style="height:40px;margin:0">행 %d</p>' % i for i in range(1, 6))
        report, page, done = self.pressed("""<button onclick="fetch('/api/items').then(r=>r.json())">불러오기</button>
<button onclick="box.style.display=''">목록</button><div id=box style="display:none;height:120px;overflow:auto">%s</div><button onclick="setTimeout(()=>document.body.style.width='2000px')">넓히기</button>
<button onclick="import('https://cdn.example.com/x.js')">외부</button>""" % rows)
        self.assertEqual(page['problems'], [])
        notes = '\n'.join(page['notes'])
        for text in ('“불러오기” 버튼 누른 뒤 오류 (이 검사에는 서버가 없어', '“목록” 버튼 누른 뒤 안쪽 스크롤 영역 div#box', '“넓히기” 버튼 누른 뒤 가로로', '“외부” 버튼 누르면 외부 주소를 사용합니다'):
            self.assertIn(text, notes)

    def keyboard(self, body, head=''):
        """The desktop page of a one-page site."""
        report = self.check(self.site(index_html=HEAD % '키보드' + head + body), keys=True)
        return report['pages'][0], b.describe(report)

    def test_keyboard_use_is_recorded_like_presses(self):
        page, text = self.keyboard('''<button id="a" onclick="out.textContent='저장했습니다'">저장</button><input type="date" aria-label="날짜">
<fieldset><label><input type="radio" name="v" checked onchange="show(0)">친구</label><label><input type="radio" name="v" onchange="show(1)">주인</label></fieldset>
<label><input type="checkbox">동의</label><button onclick="d.showModal()">열기</button><p id="out"></p><p id="owner" hidden>모인 금액</p>
<dialog id="d"><button onclick="d.close()">닫기</button></dialog><script>const out=document.querySelector('#out'),d=document.querySelector('#d');function show(n){document.querySelector('#owner').hidden=!n;}</script>''',
                                   '<style>@keyframes in{from{opacity:0}}@media (prefers-reduced-motion:no-preference){button{animation:in .3s}}</style>')
        keys = page['keyboard']
        self.assertEqual([stop['label'] for stop in keys['stops']], ['저장', '날짜', '친구', '동의', '열기'], 'the parts of a date field are one stop')
        self.assertEqual((keys['back'], keys['more'], [stop['focus'] for stop in keys['stops']]), (True, False, [True] * 5), text)
        done = {(item['label'], item['key']): item['result'] for item in keys['actions']}
        self.assertIn('저장했습니다', done['저장', 'Enter'])
        self.assertIn('초점 이동: “주인” 선택 칸 · 새로 보임: “모인 금액”', done['친구', '오른쪽 방향키'])
        self.assertIn('초점 이동: “친구” 선택 칸', done['친구', '왼쪽 방향키'])
        self.assertEqual(done['동의', 'Space'], '켜짐')
        self.assertIn('대화상자 열림, 초점 안으로 이동, Esc로 닫힘, 초점 되돌아옴', done['열기', 'Enter'])
        self.assertEqual((page['motion']['reduced'], page['motion']['same'], page['motion']['normal'] > 0), (0, True, True))
        self.assertFalse([note for note in page['notes'] if '키보드' in note or '움직임' in note], page['notes'])
        self.assertIn('Shift+Tab은 같은 순서를 거꾸로 지나갔습니다. 초점 표시가 보인 곳 5곳.', text)

    def test_what_a_keyboard_user_cannot_do_is_noted(self):
        page, text = self.keyboard('''<header style="position:fixed;top:0;left:0;right:0;height:90px;background:#fff;z-index:2">머리글</header>
<button style="position:absolute;top:20px">가려진 버튼</button><main style="margin-top:120px"><button class="plain">표시 없음</button>
<div onclick="o.textContent='눌림'">마우스 전용</div><div role="button" tabindex="0" onclick="o.textContent+='반응'">가짜 버튼</div><input class="plain" aria-label="이름"><p id="o"></p></main>''', '<style>.plain:focus{outline:none}</style>')
        notes = '\n'.join(page['notes'])
        self.assertIn('초점이 가도 모양이 바뀌지 않는 요소 2개: “표시 없음” 버튼, “이름” 입력란', notes)
        self.assertIn('Tab으로 갈 수 없는 조작 요소 1개: “마우스 전용”', notes)
        self.assertIn('마우스로는 동작하지만 Enter·Space에 반응이 없는 요소: “가짜 버튼” 버튼', notes)
        self.assertIn('초점이 갔을 때 보이지 않는 요소: “가려진 버튼” 버튼 (header에 가려짐)', notes)
        self.assertFalse(page['problems'], 'the reviewers decide whether the goal needs this')

    def test_tab_trap_and_errors_after_a_key(self):
        page, _ = self.keyboard('<button>앞</button><textarea aria-label="편집기" onkeydown="if(event.key===\'Tab\')event.preventDefault()"></textarea><button>뒤</button>')
        self.assertIn('Tab을 눌러도 “편집기” 입력란에서 벗어나지 못합니다.', '\n'.join(page['notes']))
        self.assertTrue(page['keyboard']['more'])
        page, _ = self.keyboard('<button onkeydown="if(event.key===\'Enter\')missing()">깨짐</button>')
        self.assertIn('키보드: “깨짐” 버튼에서 Enter 누른 뒤 처리되지 않은 스크립트 오류', '\n'.join(page['problems']))
        page, _ = self.keyboard('<button onkeydown="if(event.key===\'Enter\')for(;;);">멈춤</button>')
        self.assertIn('응답하지 않습니다', '\n'.join(page['problems']))

    def test_reduced_motion_is_compared_with_the_normal_setting(self):
        spin = '<style>@keyframes s{to{transform:rotate(1turn)}}#x{width:40px;height:40px;background:red;animation:s 2s infinite linear}%s</style><div id="x"></div><p>글</p>'
        page, text = self.keyboard(spin % '')
        self.assertIn('움직임 줄이기 설정에서도 움직이는 요소 1개: div#x s', '\n'.join(page['notes']))
        page, text = self.keyboard(spin % '@media (prefers-reduced-motion:reduce){*{animation-duration:.01ms!important;animation-iteration-count:1!important}}')
        self.assertEqual((page['motion']['normal'], page['motion']['reduced']), (1, 0), text)
        page, text = self.keyboard('<style>p{opacity:0}@keyframes v{to{opacity:1}}@media (prefers-reduced-motion:no-preference){p{animation:v .2s forwards}}</style><h1>제목</h1><p>사라진 본문</p>')
        self.assertIn('움직임 줄이기 설정에서 보이지 않는 글자가 있습니다', '\n'.join(page['notes']))

    def test_tab_is_followed_again_after_a_press_that_changes_where_it_can_go(self):
        page, text = self.keyboard('''<a href="#x">위</a><label><input type="radio" name="v" checked onchange="show()">친구</label><label><input type="radio" name="v" onchange="show()">주인</label>
<div id="f"><a href="other.html">친구 화면</a></div><div id="o" hidden><button style="outline:none">확인</button><span onclick="1" style="cursor:pointer">몰래</span></div><button onclick="d.showModal()">창 열기</button>
<dialog id="d"><button onclick="d.close()">닫기</button></dialog><script>const show=()=>{const own=document.querySelectorAll('input')[1].checked;f.hidden=own;o.hidden=!own;}</script>''')
        owner, dialog = page['keyboard']['views']
        self.assertEqual((owner['label'], owner['order'], owner['gone'], owner['restored']), ('주인', ['“확인” 버튼', '“창 열기” 버튼'], ['친구 화면'], True), text)
        self.assertEqual((dialog['label'], dialog['focus']), ('창 열기', '“닫기” 버튼'), text)
        notes = '\n'.join(page['notes'])
        self.assertIn('“주인” 선택 칸을 누른 뒤 나타난 요소 중 초점이 가도 모양이 바뀌지 않는 것: “확인” 버튼', notes)
        self.assertIn('“주인” 선택 칸을 누른 뒤 나타났지만 Tab으로 갈 수 없는 조작 요소: “몰래”', notes)
        self.assertIn('“주인” 선택 칸을 누른 뒤 이어서 Tab을 누르면: “확인” 버튼 → “창 열기” 버튼 · 이제 Tab으로 가지 않는 요소: “친구 화면”', text)

    def test_tab_goes_on_from_the_focus_when_the_pressed_row_is_gone(self):
        # The next row takes the place of the pressed one, so the place must not stand for the pressed button.
        body = '''<ul id="l"><li><input type="checkbox" aria-label="하린 고르기"><button onclick="take(this)">하린 받음</button></li><li><input type="checkbox" aria-label="준호 고르기"><button onclick="take(this)">준호 받음</button></li></ul>
<button>더하기</button><ul id="m"></ul><script>function take(b){const r=b.parentNode,n=r.nextElementSibling||r.previousElementSibling;%sr.remove();m.innerHTML+='<li><button>되돌리기</button></li>';}</script>'''
        page, text = self.keyboard(body % 'n.querySelector("input").focus();')
        view = page['keyboard']['views'][0]
        self.assertEqual((view['label'], view['focus'], view['order'], view['gone']), ('하린 받음', '“준호 고르기” 선택 칸', ['“준호 받음” 버튼', '“더하기” 버튼', '“되돌리기” 버튼'], ['하린 고르기']), text)
        page, text = self.keyboard(body % '')
        self.assertTrue(page['keyboard']['views'][0]['lost'], text)
        self.assertIn('“하린 받음” 버튼을 누른 뒤 초점이 어느 요소에도 남지 않음, 이어서 Tab을 누르면: ', text)

    def test_links_to_other_pages_are_followed_and_come_back(self):
        folder = self.site(index_html=HEAD % '처음' + '''<h1>처음</h1><a href="#here">이 화면</a><a href="two.html">둘째로</a><a href="gone.html">없는 곳</a><a href="two.html" target="_blank">새 창</a>
<a href="two.html?b" onclick="event.preventDefault()">막힌 링크</a><a href="https://example.com/">바깥</a><button onclick="m.hidden=false">메뉴</button><p id="m" hidden><a href="three.html">셋째로</a></p>''',
                           two_html=HEAD % '둘째' + '<h1>둘째 화면</h1><a href="index.html">처음으로</a>', three_html=HEAD % '셋째' + '<h1>셋째</h1><script>missing()</script>')
        with patch.object(b, 'typing'):
            report = b.check(folder, None, b.config(dict(AUTO, paths=['/index.html'])), self.root / 'out-links')
        page, text = report['pages'][0], b.describe(report)
        items = {item['label']: item for item in page['links']['items']}
        self.assertEqual(list(items), ['둘째로', '없는 곳', '새 창', '막힌 링크', '셋째로'], text)
        two = items['둘째로']
        self.assertEqual((two['to'], two['heading'], two['enter'], two['back']), ('/two.html', '둘째 화면', True, dict(label='처음으로', ok=True)), text)
        self.assertEqual((items['없는 곳']['status'], items['새 창']['window'], items['막힌 링크']['to'], items['셋째로']['way'], items['셋째로']['back']), (404, True, None, '“메뉴” 버튼을 누른 뒤', None), text)
        self.assertEqual((page['links']['outside'], page['problems']), (['바깥'], []), text)
        notes = '\n'.join(page['notes'])
        self.assertIn('링크: “없는 곳” → /gone.html 페이지가 열리지 않습니다 (HTTP 404)', notes)
        self.assertIn('링크: “셋째로” → /three.html 화면에서 스크립트 오류', notes)
        self.assertIn('“둘째로” → 같은 탭에서 /two.html 열림 (제목 “둘째”, 큰 제목 “둘째 화면”) · Enter로도 같은 곳으로 감 · 그 화면의 “처음으로” 링크로 돌아옴', text)

    def typed(self, body, **server):
        """The form check alone on a one-page site, as `typing` runs it."""
        with patch.object(b, 'press'), patch.object(b, 'keys'), patch.object(b, 'links'):
            self.out = self.root / ('out-' + uuid.uuid4().hex[:6])
            report = b.check(self.site(index_html=HEAD % '입력' + body, **server.pop('files', {})), None, b.config(dict(AUTO, **server)), self.out)
        return report['pages'][0], b.describe(report)

    def test_a_form_is_filled_sent_and_tried_at_its_limits(self):
        page, text = self.typed('''<form novalidate><label for="n">이름</label><input id="n" required placeholder="예: 지우" aria-describedby="ne"><p id="ne"></p>
<label for="a">금액</label><p id="ah">나만 봐요</p><input id="a" required inputmode="numeric" aria-describedby="ah ae"><p id="ae"></p><button>만들기</button></form><h2 id="p"></h2><div id="d" hidden><p>다 됐어요</p><button id="b">고치기</button></div>
<script>const $=i=>document.getElementById(i),f=document.querySelector('form');
const check=()=>{const n=$('n').value.trim()?'':'이름을 적어 주세요',v=+$('a').value.replace(/,/g,''),a=v>=1000&&v<=50000?'':'1천 원부터 5만 원까지예요';$('ne').textContent=n;$('ae').textContent=a;return !n&&!a;};
let sent=false;f.oninput=e=>{$('p').textContent=$('n').value;if(e.target.id==='a'&&/^[\\d,]+$/.test(e.target.value))e.target.value=(+e.target.value.replace(/,/g,'')).toLocaleString('en');if(sent)check();};
f.onsubmit=e=>{e.preventDefault();sent=true;if(check()){f.hidden=true;$('d').hidden=false;}};$('b').onclick=()=>{f.hidden=false;$('d').hidden=true;};</script>''')
        form = page['typing']['forms'][0]
        self.assertEqual([(f['label'], f['typed'], f['held']) for f in form['fields']], [('이름', '지우', '지우'), ('금액', '10000', '10,000')], text)
        self.assertEqual(form['fields'][0]['new'], ['지우'], 'a live preview is seen')
        self.assertEqual(form['fields'][1]['middle'], dict(start='123,456', value='1,293,456', after=False), 'the script moves the cursor to the end')
        self.assertIn('다 됐어요', form['result'])
        self.assertEqual(form['back'], dict(label='고치기', kept=True))
        tries = {p['label']: {t['value']: (t['verdict'], t['text']) for t in p['tries']} for p in form['probes']}
        self.assertEqual(tries['이름']['   '], ('refused', '이름을 적어 주세요'))
        self.assertEqual({k: v[0] for k, v in tries['금액'].items() if k in ('999', '1000', '50000', '50001')}, {'999': 'refused', '1000': 'accepted', '50000': 'accepted', '50001': 'refused'}, text)
        self.assertEqual(tries['금액']['999'][1], '1천 원부터 5만 원까지예요', 'without the help text that is always there')
        self.assertEqual([p['cleared'] for p in form['probes']], [True, True])
        self.assertFalse(form['long']['tag'])
        self.assertFalse(page['problems'] + page['notes'])
        self.assertEqual([shot['name'] for shot in form['shots']], ['0-typed-0.jpg', '0-typed-1.jpg'])
        for shot in form['shots']:
            self.assertTrue(b.SHOT.fullmatch(shot['name']) and (self.out / shot['name']).is_file())
        self.assertIn('커서는 다른 자리로 튐', text)

    def test_fields_that_a_press_brings_up_are_filled_too(self):
        # Two choices with their own fields, a limit at each end, and a send button that is not a submit button.
        page, text = self.typed('''<form onsubmit="event.preventDefault()"><label><input type="radio" name="w" value="g">선물</label><label><input type="radio" name="w" value="l">편지만</label>
<div id="f" hidden><label>이름 <input id="n"></label><label id="m">금액 <input id="a" inputmode="numeric" aria-describedby="e"></label><p id="e"></p><button type="button" onclick="send()">보냈어요</button></div></form><p id="done" hidden>마쳤어요</p>
<script>const $=i=>document.getElementById(i),q=document.forms[0];q.onchange=()=>{if(q.w.value){$('f').hidden=false;$('m').hidden=q.w.value!=='g';}};
function send(){const v=+$('a').value;$('e').textContent='';if(q.w.value==='g'&&!(v>=1000))$('e').textContent='1,000원 이상';else if(q.w.value==='g'&&v>=50000)$('e').textContent='50,000원 미만';else{q.hidden=true;$('done').hidden=false;}}</script>''')
        gift, letter = page['typing']['forms']
        self.assertEqual([(form['way'], [f['label'] for f in form['fields']], form['send']) for form in (gift, letter)],
                         [('“선물” 선택 칸을 누른 뒤', ['이름', '금액'], '보냈어요'), ('“편지만” 선택 칸을 누른 뒤', ['이름'], '보냈어요')], text)
        tries = {t['value']: t['verdict'] for probe in gift['probes'] if probe['label'] == '금액' for t in probe['tries']}
        self.assertEqual([tries[v] for v in ('999', '1000', '49999', '50000')], ['refused', 'accepted', 'accepted', 'refused'], text)
        self.assertIn('새로 보임: “마쳤어요”', letter['result'])
        self.assertIn('입력: “선물” 선택 칸을 누른 뒤 나타난 양식의 칸 2개에', text)

    def test_every_way_to_a_field_is_walked(self):
        # A menu, then a dialog; the row buttons open the same one. The form outside stays its own.
        page, text = self.typed('''<input aria-label="검색어"><button>검색</button><button onclick="m.hidden=false">메뉴</button><div id="m" hidden><button onclick="d.showModal()">새 메모</button></div>
<dialog id="d"><form method="dialog"><input aria-label="메모"><button>저장</button></form></dialog><ul><li><button onclick="d.showModal()">고치기</button></li><li><button onclick="d.showModal()">고치기</button></li></ul>''')
        self.assertEqual([(form['way'], [f['label'] for f in form['fields']]) for form in page['typing']['forms']], [('', ['검색어']), ('“새 메모” 버튼을 누른 뒤', ['메모'])], text)
        # A field that depends on a list, then a second step, and at 390px the first choice makes the page too wide.
        page, text = self.typed('''<form id="one"><select aria-label="받는 법" onchange="x.hidden=this.value!=='집'"><option value="">고르기</option><option>집</option></select><label id="x" hidden>주소 <input></label><button type="button" onclick="one.hidden=true;two.hidden=false">다음</button></form>
<form id="two" hidden onsubmit="event.preventDefault();two.hidden=true;end.hidden=false"><label>전화 <input type="tel"></label><button>완료</button></form>
<button onclick="w.hidden=false">메모 쓰기</button><div id="w" hidden><div style="width:600px">넓은 줄</div><textarea aria-label="메모"></textarea><button>저장</button></div><p id="end" hidden>끝</p>''')
        forms = {form['way']: form for form in page['typing']['forms']}
        self.assertIn('“다음” 버튼으로 보낸 뒤', forms, text)
        self.assertIn('새로 보임: “끝”', forms['“다음” 버튼으로 보낸 뒤']['result'], text)
        self.assertTrue(any([f['label'] for f in form['fields']] == ['받는 법', '주소'] for form in forms.values()), text)
        self.assertRegex('\n'.join(page['notes']), '입력: 모바일 390px에서 “메모 쓰기” 버튼을 누른 뒤 가로로 [0-9]+px 넘칩니다')

    def test_what_goes_wrong_with_typed_text_is_found(self):
        page, text = self.typed('''<input id="t" placeholder="할 일"><button onclick="l.innerHTML+='<li style=white-space:nowrap>'+t.value+'</li>'">추가</button><ul id="l"></ul><script>const t=document.querySelector('#t'),l=document.querySelector('#l');</script>''')
        notes = '\n'.join(page['notes'])
        self.assertIn('실제 HTML로 처리됩니다', notes)
        self.assertRegex(notes, r'모바일 390px에서 긴 글을 적어 보낸 뒤 가로로 \d+px 넘칩니다')
        self.assertIn('새로 보임: “예시 할 일”', page['typing']['forms'][0]['result'])
        self.assertFalse(page['problems'], 'the reviewers weigh these')
        page, _ = self.typed('<form onsubmit="event.preventDefault();missing()"><input aria-label="이름"><button>저장</button></form>')
        self.assertIn('입력: 예시 값을 보낸 뒤 처리되지 않은 스크립트 오류', '\n'.join(page['problems']))
        page, _ = self.typed('<input aria-label="이름" oninput="for(;;);">')
        self.assertIn('입력하거나 보내는 중에 페이지가 응답하지 않습니다.', page['problems'])

    def test_forms_the_browser_itself_checks(self):
        page, text = self.typed('''<form onsubmit="event.preventDefault();this.hidden=true;document.body.append('보냈어요')"><label>메일 <input type="email" required></label><label>나이 <input type="number" min="14" max="99" required></label>
<select aria-label="지역"><option value="">고르세요</option><option>서울</option></select><label><input type="checkbox" required>동의</label><input type="password" aria-label="비밀번호" minlength="8"><input type="file"><button>가입</button></form>''')
        form = page['typing']['forms'][0]
        self.assertEqual([f['typed'] for f in form['fields']], ['test@example.com', '56', '서울', 'on', 'Example-1234'], text)
        self.assertIn('보냈어요', form['result'])
        tries = {p['label']: {t['value']: t['verdict'] for t in p['tries']} for p in form['probes']}
        self.assertEqual(tries['메일'], {'example': 'refused'})
        self.assertEqual({k: tries['나이'][k] for k in ('13', '14', '99', '100')}, {'13': 'refused', '14': 'accepted', '99': 'accepted', '100': 'refused'}, text)
        page, text = self.typed('<form><input aria-label="이름" oninput="document.querySelector(\'button\').disabled=this.value.length<90"><button disabled>저장</button></form>')
        self.assertTrue(page['typing']['forms'][0]['stuck'])
        self.assertIn('예시 값이 받아들여지지 않아', text)
        page, text = self.typed('<p>글만 있음</p>')
        self.assertEqual((page['typing'], '입력:' in text), (dict(forms=[], left=0, openers_left=0), False))

    def test_presses_are_bounded_and_can_be_turned_off(self):
        many = ''.join('<p><button onclick="this.after(1)">행 %d</button></p>' % i for i in range(30)) + '<a href="#x" onclick="this.after(2)">다른 종류</a>'
        report, page, done = self.pressed(many)
        self.assertEqual((len(done), page['clicks_left']), (9, 22))
        self.assertIn('다른 종류', done)
        report, page, done = self.pressed('<div>' + ''.join('<button onclick="this.after(1)">칸 %d</button>' % i for i in range(30)) + '</div>')
        self.assertEqual((len(done), page['clicks_left']), (20, 10), 'buttons side by side are usually different, so more of them are pressed')
        report = self.check(self.site(index_html=HEAD % 'x' + '<button onclick="boom()">저장</button>'), dict(AUTO, clicks=False))
        self.assertTrue(report['passed'])
        self.assertNotIn('clicks', report['pages'][0])

    def test_the_page_cannot_reach_the_internet_or_other_local_servers(self):
        hits = []

        class Other(http.server.BaseHTTPRequestHandler):
            def do_GET(handler):
                hits.append(handler.path)
                handler.send_response(200)
                handler.end_headers()

            def log_message(handler, *_):
                pass
        other = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Other)
        threading.Thread(target=other.serve_forever, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        local = 'http://127.0.0.1:%d/' % other.server_address[1]
        report = self.check(self.site(index_html=HEAD % 'x' + '<p>글</p><script src="https://cdn.example.com/lib.js"></script><script>fetch("%s",{mode:"no-cors"});lib.start()</script>' % local))
        self.assertEqual(hits, [])
        self.assertTrue(report['passed'], 'a blocked CDN says nothing about the code')
        notes = '\n'.join(report['pages'][0]['notes'])
        self.assertIn('https://cdn.example.com/lib.js', notes)
        self.assertIn(local, notes)
        self.assertIn('lib is not defined', notes)

    def test_presses_on_a_project_server_only_change_its_copy(self):
        app = ('import http.server,os,sys\nclass H(http.server.BaseHTTPRequestHandler):\n'
               ' def send(s,code,text):\n  s.send_response(code);s.send_header("Content-Type","text/html; charset=utf-8");s.end_headers();s.wfile.write(text.encode())\n'
               ' def do_GET(s):\n  if s.path.startswith("/broken"):return s.send(500,"고장")\n  s.send(200,"<title>서버</title><p>파일 "+("있음" if os.path.exists("data.txt") else "없음")+"</p><form method=post action=/delete><button>모두 지우기</button></form><form action=/broken><button>고장 화면</button></form>")\n'
               ' def do_POST(s):\n  os.remove("data.txt") if os.path.exists("data.txt") else None;s.do_GET()\n def log_message(s,*a):pass\n'
               'http.server.HTTPServer(("127.0.0.1",int(sys.argv[1])),H).serve_forever()\n')
        folder = self.site(**{'app.py': app, 'data.txt': '중요'})
        report = self.check(folder, dict(paths=[], command=['python3', 'app.py', '{port}']))
        page = report['pages'][0]
        self.assertEqual([c['label'] for c in page['clicks']], ['모두 지우기', '고장 화면'])
        self.assertIn('이동: /delete', page['clicks'][0]['result'])
        self.assertTrue((folder / 'data.txt').exists(), 'the verified work copy keeps its file')
        self.assertEqual(len(page['problems']), 1, page)
        self.assertIn('“고장 화면” 버튼 누른 뒤 페이지가 열리지 않습니다: /broken', page['problems'][0])

    def test_hidden_and_outside_files_are_not_served(self):
        folder = self.site(index_html=HEAD % 'x' + '<p>글</p>', **{'.env': 'SECRET'})
        (self.root / 'outside.html').write_text('outside')
        (folder / 'link.html').symlink_to(self.root / 'outside.html')
        for path in ('/.env', '/.git/config', '/link.html', '/%2e%2e/outside.html', '/'):
            report = self.check(folder, dict(paths=[path], command=None))
            self.assertEqual(report['passed'], path == '/', path)

    def test_project_server_runs_on_a_private_copy(self):
        app = ('import http.server,os,sys\nopen("cache.db","w").write("x")\n'
               'class H(http.server.BaseHTTPRequestHandler):\n def do_GET(s):\n  s.send_response(200);s.send_header("Content-Type","text/html; charset=utf-8");s.end_headers();s.wfile.write("<title>서버</title><p>동작</p>".encode())\n'
               'print("listening",flush=True)\nhttp.server.HTTPServer(("127.0.0.1",int(sys.argv[1])),H).serve_forever()\n')
        folder = self.site(**{'app.py': app})
        report = self.check(folder, dict(paths=[], command=['python3', 'app.py', '{port}']))
        self.assertTrue(report['passed'], report)
        self.assertEqual(report['pages'][0]['title'], '서버')
        self.assertIn('listening', report['server_output'])
        self.assertFalse((folder / 'cache.db').exists())
        crashed = self.check(self.site(**{'app.py': 'raise SystemExit("설정 오류")'}), dict(paths=[], command=['python3', 'app.py']))
        self.assertFalse(crashed['passed'])
        self.assertIn('설정 오류', crashed['server_output'])
        with patch.object(b.Server.ready, '__defaults__', (1,)), self.assertRaises(b.Environment):
            self.check(self.site(**{'app.py': 'import time;time.sleep(60)'}), dict(paths=[], command=['python3', 'app.py']))

    def page_flow(self, html, **extra):
        (self.project / 'index.html').write_text('<!doctype html><title>이전</title><p>이전</p>')
        r.git(self.project, 'add', '.')
        r.git(self.project, 'commit', '-m', 'page')
        for name in ('claude', 'codex'):
            path = self.bin / name
            path.write_text(path.read_text().replace("if '구현 담당' in prompt and", 'if \'구현 담당\' in prompt:pathlib.Path("index.html").write_text(' + repr(html) + ")\nif '구현 담당' in prompt and", 1))
        task, old, data = self.flow()
        self.engine.pause(old['id'], cancel=True)
        return task, self.engine.create(task['id'], dict(data, id=uuid.uuid4().hex, browser=AUTO, **extra))

    def test_flow_checks_the_changed_page_and_hands_the_captures_to_the_reviewers(self):
        task, flow = self.page_flow(HEAD % '새 화면' + '<h1>새 화면</h1>')
        done = self.complete_flow(flow)
        self.assertEqual(done['status'], 'awaiting_approval', done)
        self.assertEqual([a['stage'] for a in done['attempts']], ['plan', 'code', 'validate', 'browser', 'test', 'review'])
        self.assertEqual([p['path'] for p in done['browser']['pages']], ['/index.html'] * 2)
        self.assertEqual(done['browser']['digest'], done['verified_digest'])
        attempts = {a['stage']: r.detail(self.store, a['run_id']) for a in done['attempts']}
        folder = str(b.folder(self.store, attempts['browser']['id']))
        for stage in ('test', 'review'):
            self.assertIn('제목: 새 화면', attempts[stage]['handoff'])
            self.assertIn(folder, attempts[stage]['handoff'])
            found = b.images(self.store, attempts[stage])
            self.assertEqual(found, [folder + '/0-desktop.jpg', folder + '/0-mobile.jpg'])
        with patch.object(execution_worker, 'executable', side_effect=lambda name: name):
            for tool, expected in (('codex', '--image=' + ','.join(found)), ('claude', folder)):
                self.assertIn(expected, execution_worker.command(dict(attempts['test'], tool=tool, images=found)))
        self.assertEqual(b.images(self.store, attempts['code']), [])
        from kanban import task_report
        self.assertIn('브라우저 확인', task_report.build(self.store, task['id'])['markdown'])

    def test_broken_page_goes_back_to_code_and_is_bounded(self):
        _, flow = self.page_flow(HEAD % 'x' + '<p>글</p><script>missing()</script>')
        done = self.complete_flow(flow)
        self.assertEqual((done['status'], done['stage'], done['restart_code']), ('paused', 'browser', True), done)
        self.assertIn('missing is not defined', done['feedback'])
        self.assertNotIn('test', [a['stage'] for a in done['attempts']], 'no AI is asked about a page that does not run')

    def test_a_check_that_cannot_run_never_changes_code(self):
        _, flow = self.page_flow(HEAD % 'x' + '<p>글</p>')
        with patch.dict('os.environ', KANBAN_CHROME='/nonexistent'):
            done = self.complete_flow(flow)
        self.assertEqual((done['status'], done['stage'], done.get('restart_code')), ('paused', 'browser', None), done)
        self.assertIn('Chrome을 찾지 못했습니다', done['error'])
        again = self.complete_flow(self.engine.resume(flow['id'], {}))
        self.assertEqual(again['status'], 'awaiting_approval', again)
        self.assertEqual([a['stage'] for a in again['attempts']].count('code'), 1)

    def test_creation_rules(self):
        task, old, data = self.flow()
        self.engine.pause(old['id'], cancel=True)
        make = lambda **v: self.engine.create(task['id'], dict(data, id=uuid.uuid4().hex, **v))
        with self.assertRaises(ValueError):
            make(browser=AUTO, max_runs=5)
        with self.assertRaises(ValueError):
            make(browser=dict(paths=['x'], command=None))
        with patch.dict('os.environ', KANBAN_CHROME='/nonexistent'), self.assertRaises(ValueError):
            make(browser=AUTO)
        self.assertNotIn('browser_check', make())

    def test_project_default_is_kept_when_only_the_command_is_saved(self):
        save = lambda **v: workspace_overview.save_project_settings(self.store, dict(board_id=self.board['id'], **v))
        self.assertEqual(save(validation=['pytest'], browser=AUTO)['browser'], AUTO)
        self.assertEqual(save(validation=None)['browser'], AUTO)
        with self.assertRaises(ValueError):
            save(validation=None, browser=dict(paths=['x'], command=None))
        self.assertIsNone(save(validation=None, browser=None)['browser'])


if __name__ == '__main__':
    unittest.main()

"""Fixed, local desktop interactions. Report observations, never a verdict."""
import json
import time

from .browser_clicks import COMMON, DIALOG_OPENER
from .browser_keys import strike
from .browser_links import where
from .browser_typing import FIELDS, Form, Stuck

TITLES = dict(folds='질문 펼치기와 닫기', forms='입력 오류 수정과 재제출',
              tabs='탭 전환과 복귀', popup='팝업 닫기와 포커스', back='브라우저 뒤로 가기')


def read(page, script, key=''):
    return page.run('(key=>{' + COMMON + script + '})(' + json.dumps(key) + ')')


def press(page, key, deadline):
    if time.monotonic() >= deadline:
        return False
    hit = page.press(key)
    return hit and hit['hit'] and clean(page)


def clean(page):
    events = page.happened()
    return not any(events[k] for k in ('errors','external','windows','downloads','failed')) and (
        page.run('location.origin') == page.origin)


def tabs(page, deadline):
    keys = read(page, """
    const tabs=[...document.querySelectorAll('[role=tab]')].filter(seen);
    const first=tabs.find(t=>t.getAttribute('aria-selected')==='true')||tabs[0];
    const next=tabs.find(t=>t!==first&&t.closest('[role=tablist]')===first.closest('[role=tablist]'));
    return next?[first,next].map(t=>[path(t),text(t)]):null;""")
    if not keys:
        return
    def status():
        return read(page, """
        const list=s=>[...document.querySelectorAll(s)].filter(seen).slice(0,6).map(text).join(', ')||'없음';
        return '선택 '+list('[role=tab][aria-selected=true]')+' · 표시 '+list('[role=tabpanel]')+
               ' · 포커스 '+(document.activeElement===document.body?'본문':text(document.activeElement));""")
    steps = [('시작',status())]
    for key,label in reversed(keys):
        if not press(page,key,deadline):
            return
        steps.append((label+' 클릭',status()))
    if page.run('document.activeElement.matches("[role=tab]")'):
        strike(page,'ArrowRight')
        page.settle()
        steps.append(('오른쪽 방향키',status()))
    return steps


DIALOG = """
const dialog=[...document.querySelectorAll('dialog,[role=dialog],[role=alertdialog],[popover]')].find(seen);
"""


def popup(page, deadline):
    key = read(page, DIALOG+DIALOG_OPENER+"""
    const open=[...document.querySelectorAll('button,[role=button]')].find(e=>seen(e)&&opensDialog(e));
    return !dialog&&open?path(open):null;""")
    if not key:
        return
    def status():
        return read(page, DIALOG+"""
        const focus=document.activeElement;
        return (dialog?'표시 '+text(dialog):'닫힘')+' · 포커스 '+
          (focus===document.querySelector(key)?'열기 버튼':dialog?.contains(focus)?'팝업 내부':'기타');""",key)
    label = read(page,'return text(document.querySelector(key));',key)
    if not press(page,key,deadline):
        return
    steps = [(label+' 클릭',status())]
    if read(page,DIALOG+'return !!dialog;'):
        strike(page,'Escape')
        page.settle()
        steps.append(('Esc',status()))
        if not read(page,DIALOG+'return !!dialog;'):
            if not press(page,key,deadline):
                return steps
            steps.append(('다시 열기',status()))
        close = read(page,DIALOG+"""
        const btn=[...(dialog?.querySelectorAll('button,[role=button]')||[])].find(e=>seen(e)&&
          /^(닫기|취소|close|cancel|×|x)$/i.test(text(e)));
        return btn?path(btn):null;""")
        if close and press(page,close,deadline):
            steps.append(('닫기 클릭',status()))
    return steps


def back(page, deadline):
    key = read(page, """
    const a=[...document.querySelectorAll('a[href]')].find(e=>seen(e)&&!e.hasAttribute('download')&&
      (!e.target||e.target==='_self')&&e.origin===location.origin&&e.href.split('#')[0]!==location.href.split('#')[0]);
    return a?path(a):null;""")
    if not key:
        return
    def status():
        _,title,heading = where(page)
        return page.run('location.pathname')[:160]+' · '+(heading or title)
    history = page.call('Page.getNavigationHistory')
    prior = history['entries'][history['currentIndex']]['id']
    steps = [('시작',status())]
    if not press(page,key,deadline):
        return
    steps.append(('내부 링크 클릭',status()))
    history = page.call('Page.getNavigationHistory')
    index = history['currentIndex']
    if not index or history['entries'][index-1]['id'] != prior:
        return
    page.browser.events = []
    page.call('Page.navigateToHistoryEntry',entryId=prior)
    page.settle()
    steps.append(('뒤로 가기',status()))
    return steps


def forms(page, deadline):
    fields = page.run(FIELDS)
    target = next((f for f in fields if f['required'] and f['send'] and
                   f['type'] in ('text','email','textarea','number','url')),None)
    if not target:
        return
    fields = [f for f in fields if f['form']==target['form']]
    if len(fields)>6 or any(f['least']>200 or f['type']=='password' for f in fields):
        return
    if not read(page, """
    const b=document.querySelector(key), f=b?.form;
    if(!f||new URL(b.formAction&&b.hasAttribute('formaction')?b.formAction:f.action).origin!==location.origin||
       f.querySelector('input[type=password],input[type=file],[autocomplete^="cc-"]'))return false;
    window.__probeSubmits=0;
    f.addEventListener('submit',()=>window.__probeSubmits++,true);
    return true;""",target['send']):
        return
    def status():
        return read(page, """
        const e=document.querySelector(key);
        const messages=[...document.querySelectorAll('[role=alert],[role=status]')].filter(seen).slice(0,2).map(text);
        return '입력 '+(!e?'사라짐':e.matches(':invalid,[aria-invalid=true]')?'오류':'오류 표시 없음')+
          ' · 누적 submit 이벤트 '+(window.__probeSubmits??'화면 변경')+' · 안내 '+(messages.join(', ')||'없음');""",target['key'])
    form = Form(page,fields,False,dict(notes=[],problems=[]),page.load)
    try:
        form.fill({target['key']:''})
        if not press(page,target['send'],deadline):
            return
        steps = [(target['label']+' 필수 칸 비우고 제출',status())]
        if not page.run('window.__probeSubmits===0'):
            return steps
        form.put(target,form.values[target['key']])
        steps.append(('예시 값 입력',status()))
        if press(page,target['send'],deadline):
            steps.append(('다시 제출',status()))
        return steps
    except Stuck:
        return


def observe(kind, page, deadline):
    steps = dict(forms=forms,tabs=tabs,popup=popup,back=back)[kind](page,deadline)
    if steps and clean(page) and time.monotonic() < deadline:
        return dict(path=page.path, kind=kind, title=TITLES[kind],
                    steps=[dict(action=a,result=r) for a,r in steps])

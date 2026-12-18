"""Optional Chrome coverage uses only the check's loopback fixture server."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from kanban import browser_check as b, browser_typing as t


def ordinary(*args):
    return dict(forms=[], left=0, openers_left=0, problems=[], notes=[])


def desktop(path='/'):
    return dict(path=path, viewport='desktop', problems=[], notes=[])


def context(report):
    return b.context(None, dict(browser=dict(report, digest='a'), verified_digest='a'))


class ImeTests(unittest.TestCase):
    def probe(self, *states):
        replies = iter(states)
        edits = []

        def call(method, **params):
            if method == 'Runtime.evaluate':
                return dict(result=dict(value=next(replies)))
            edits.append((method, params))

        return t.observe_ime(call, Mock()), edits

    def test_sequence_counts_privacy_and_context(self):
        state = dict(active=True, matches=True, value='PRIVATE', label='PRIVATE')
        final = dict(state, matches=False, compositionstart=1, compositionupdate=4,
                     compositionend=1, composingInputs=3)
        result, edits = self.probe(True, state, dict(state, matches=False), state, final)
        self.assertEqual(edits, [('Input.imeSetComposition', dict(text=c, selectionStart=1, selectionEnd=1))
                                 for c in 'ㅎ하한'] + [('Input.insertText', dict(text='한'))])
        self.assertEqual(result['steps'], [True, False, True])
        self.assertFalse(result['committed'])
        self.assertNotIn('PRIVATE', json.dumps(result))
        report = dict(pages=[dict(desktop(), ime=result, typing=dict(forms=[], left=0))])
        for text in (b.describe(report), context(report)):
            for phrase in ('CDP', '실제 OS', '갱신 4회', '조합 중 입력 3회', '확정값 불일치'):
                self.assertIn(phrase, text)
            self.assertNotIn('조작과 외부 서비스는', text)
        del report['pages'][0]['ime']
        self.assertNotIn('CDP', context(report))

    @unittest.skipUnless(shutil.which('node'), 'Node is needed for the DOM stub')
    def test_selector_skips_sensitive_locked_and_nonempty_fields(self):
        script = """
        const listeners={}, window={addEventListener(k,f){listeners[k]=f}}, getComputedStyle=()=>({});
        const fields=[
          {type:'password'}, {name:'apiKey'}, {labels:[{textContent:'API 키'}]}, {placeholder:'복구 코드'}, {title:'비상 백업코드'}, {name:'access_key'}, {placeholder:'개인 키'}, {placeholder:'비밀번호'},
          {labels:[{textContent:'인증번호'}]}, {autocomplete:'one-time-code'},
          {readOnly:true}, {closest:()=>true}, {value:' '}, {inputMode:'numeric'},
          {checkVisibility:()=>false}, {name:'licenseNumber'}, {placeholder:'운전면허번호'},
          ...['API key','API키','개인키','접근 키','액세스 키','액세스_키','액세스-키',
              'access  key','backup code','BackupCode','backup_code'].map(placeholder=>({placeholder})),
          {name:'authCode'}, {name:'cardNumber'}, {name:'author'}, {id:'new-card-title'}, {type:'search'}
        ].map((props,i)=>Object.assign({
          isConnected:true, tagName:'INPUT', type:'text', inputMode:'', value:'',
          closest:()=>null, checkVisibility:()=>true, getAttribute(k){return this[k]},
          getBoundingClientRect:()=>({x:i,y:0,width:2,height:2}),
          focus(){document.activeElement=this}
        },props));
        const document={querySelectorAll:()=>fields, getElementById:()=>null,
                        elementFromPoint:x=>fields[x-1]};
        const selected = """ + t.IME_READY + """;
        if(!selected || document.activeElement.name!=='author')process.exit(1);
        for(const f of Object.values(listeners)){
          f({target:fields[0],isTrusted:true,isComposing:true});
          f({target:document.activeElement,isTrusted:false,isComposing:true});
        }
        const state=window.__kanbanIme('');
        if(state.compositionend!==1 || state.compositionstart || state.compositionupdate || state.composingInputs)process.exit(2);
        document.activeElement.value='occupied';
        if(!(""" + t.IME_READY + """) || document.activeElement.id!=='new-card-title')process.exit(3);
        for(const label of ['API 키워드','API키워드','개인 키워드']){
          const target=fields[fields.length-2];
          target.placeholder=label;
          if(!(""" + t.IME_READY + """) || document.activeElement!==target)process.exit(4);
        }
        """
        subprocess.run(['node', '-e', script], check=True, timeout=5)

    def test_absent_or_changed_target(self):
        self.assertEqual(self.probe(False), (dict(status='no_target'), []))
        result, edits = self.probe(True, dict(active=False, matches=False, compositionstart=1,
                                              compositionupdate=2, compositionend=0, composingInputs=1, value='PRIVATE'))
        self.assertEqual(result['status'], 'interrupted')
        self.assertEqual(len(edits), 1)
        self.assertNotIn('PRIVATE', str(result))
        report = dict(pages=[dict(desktop(), ime=result)])
        for output in (b.describe(report), context(report)):
            for phrase in ('중단', '시작 1회', '갱신 2회', '끝 0회', '조합 중 입력 1회', '단계별 값 불일치', '확정값 미실행'):
                self.assertIn(phrase, output)

    def test_unrun_does_not_imply_typing(self):
        for status in ('no_target', 'budget', 'skipped'):
            page = dict(desktop(), ime=dict(status=status), clicks=[dict(fresh=False, label='ok', result='ok')])
            self.assertIn('글자 입력, ', context(dict(pages=[page])))

    def test_cleanup_timeout_keeps_observation(self):
        browser = Mock()
        browser.call.side_effect = [dict(browserContextId='new'), dict(targetId='tab'), dict(sessionId='s'),
                                    {}, {}, {}, {}, {}, TimeoutError()]
        with patch.object(t, 'observe_ime', return_value=dict(status='observed')) as observe:
            self.assertEqual(t.ime(browser, '/', t.time.monotonic() + 5), observe.return_value)
        self.assertEqual(browser.call.call_args.args[0], 'Target.disposeBrowserContext')

    def test_all_forms_first_and_errors_stay_local(self):
        pages = [desktop('/a'), desktop('/b'), dict(desktop(), viewport='mobile'),
                 dict(desktop('/c'), problems=['existing'])]
        report = dict(pages=pages)
        order = []

        def explore(*args):
            order.append(args[2])
            return ordinary()

        def probe(browser, url, deadline):
            order.append(url)
            raise TimeoutError if url.endswith('/a') else ValueError('PRIVATE')

        with patch.object(t, 'explore', explore), patch.object(t, 'ime', probe):
            b.typing(None, 1, report, ['/a', '/b', '/c'], None, False)
        self.assertEqual(order, ['/a', '/b', 'http://127.0.0.1:1/a', 'http://127.0.0.1:1/b'])
        self.assertEqual([p.get('ime', {}).get('status') for p in pages], ['timeout', 'error', None, 'skipped'])
        self.assertNotIn('PRIVATE', str(report))
        self.assertEqual(pages[1]['problems'], [])
        self.assertEqual(pages[1]['typing'], dict(forms=[], left=0, openers_left=0))

    def test_budget_and_disposal(self):
        browser = Mock()
        with patch.object(t.time, 'monotonic', return_value=10):
            self.assertEqual(t.ime(browser, '/', 11), dict(status='budget'))
            browser.call.assert_not_called()
            browser.call.side_effect = [dict(browserContextId='new'), TimeoutError(), {}]
            with self.assertRaises(TimeoutError):
                t.ime(browser, '/', 13)
        self.assertEqual(browser.call.call_args.args[0], 'Target.disposeBrowserContext')
        for call in browser.call.call_args_list:
            self.assertLessEqual(call.kwargs['seconds'], 3)

    def test_exhausted_typing_budget(self):
        page = desktop()
        with patch.object(b, 'TYPE_SECONDS', 0), patch.object(t, 'ime') as probe:
            b.typing(None, 1, dict(pages=[page]), ['/'], None, False)
        probe.assert_not_called()
        self.assertEqual(page['ime']['status'], 'budget')


@unittest.skipUnless(os.environ.get('KANBAN_TEST_IME_CHROME') == '1', 'opt in with KANBAN_TEST_IME_CHROME=1')
class ChromeImeTests(unittest.TestCase):
    excluded = '''
    <label>API 키<input></label><input aria-label="복구 코드"><textarea placeholder="백업 코드"></textarea><input name=licenseNumber><label>운전면허번호<input></label><input type=password><input name=api_key><label>인증번호<input></label>
    <input autocomplete=one-time-code><input type=email><input inputmode=numeric>
    <input readonly><input disabled><fieldset disabled><input></fieldset>
    <input aria-readonly=true><input inert><input hidden><input style="opacity:0">
    <input style="position:absolute;top:2000px"><textarea>PRIVATE</textarea>'''

    def check_page(self, body, enabled=True):
        with tempfile.TemporaryDirectory() as root:
            site, out = Path(root) / 'site', Path(root) / 'out'
            site.mkdir()
            (site / 'index.html').write_text('<!doctype html><meta charset=utf-8><p>fixture</p>' + body)
            settings = b.config(dict(paths=['/index.html'], command=None, clicks=enabled))
            with patch.object(b, 'press'), patch.object(b, 'keys'), patch.object(b, 'links'), patch.object(t, 'explore', ordinary):
                report = b.check(site, None, settings, out)
            self.assertTrue(report['passed'], report)
            self.assertEqual(json.loads((out / 'report.json').read_text()), report)
            self.assertNotIn('ime', report['pages'][1])
            return report['pages'][0].get('ime')

    def test_first_safe_field_events_and_no_submission(self):
        body = self.excluded + '''
        <form><input type=search name=author id=target><textarea></textarea><button>send</button></form>
        <script>
        window.edits = new Set(); window.sent = false;
        document.addEventListener('input', e=>edits.add(e.target));
        document.addEventListener('submit', e=>{sent=true;e.preventDefault()});
        </script>'''
        checks = []
        observe = t.observe_ime

        def inspect(call, drain):
            result = observe(call, drain)
            checks.append(call('Runtime.evaluate', expression=
                "edits.size===1 && edits.has(document.querySelector('#target')) && !sent && document.querySelector('#target').value==='한'",
                returnByValue=True)['result']['value'])
            return result

        with patch.object(t, 'observe_ime', inspect):
            item = self.check_page(body)
        self.assertEqual(checks, [True])
        self.assertEqual(item['steps'], [True] * 3)
        self.assertTrue(item['committed'])
        for name in ('compositionstart', 'compositionupdate', 'compositionend', 'composingInputs'):
            self.assertGreater(item[name], 0)
        self.assertNotIn('PRIVATE', str(item))

    def test_mismatch_is_only_an_observation(self):
        item = self.check_page('''<textarea></textarea><script>
            document.querySelector("textarea").addEventListener("compositionend",function(){
                setTimeout(()=>this.value="PRIVATE",20)
            })
        </script>''')
        self.assertFalse(item['committed'])
        self.assertNotIn('PRIVATE', str(item))

    def test_lock_during_composition(self):
        item = self.check_page('<input id=new-card-title oninput="this.readOnly=true"><textarea></textarea>')
        self.assertEqual(item['status'], 'interrupted')
        self.assertEqual(len(item['steps']), 1)
        self.assertGreater(item['composingInputs'], 0)
        self.assertNotIn('committed', item)

    def test_no_target_and_disabled(self):
        self.assertEqual(self.check_page(self.excluded), dict(status='no_target'))
        self.assertIsNone(self.check_page('<input>', False))

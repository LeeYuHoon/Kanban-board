import contextlib
import io
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from kanban import ollama_worker as o, execution_errors

class OllamaExecutionTests(unittest.TestCase):
    def test_file_tool_round_trip_and_explicit_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            responses=[{'capabilities':['tools']},{'done':True,'message':{'role':'assistant','content':'','tool_calls':[{'function':{'name':'write_file','arguments':{'path':'answer.txt','content':'42'}}}]}},{'done':True,'message':{'role':'assistant','content':'완료'}}]
            with patch.object(o,'request',side_effect=responses) as request,patch.object(o.Path,'cwd',return_value=Path(tmp)),patch.object(o.sys,'stdin',io.StringIO('write answer')),contextlib.redirect_stdout(io.StringIO()) as output:
                o.run('qa-local','medium','write')
            self.assertEqual((Path(tmp)/'answer.txt').read_text(),'42')
            self.assertIn('turn.completed',output.getvalue())
            self.assertEqual(request.call_args_list[1].args[1]['think'],'medium')
            self.assertEqual(request.call_args_list[2].args[1]['messages'][-2]['role'],'tool')

    def test_cloud_model_and_missing_completion_fail_closed(self):
        with patch.object(o,'request') as request:
            with self.assertRaises(ValueError):o.run('remote:cloud','default','read')
            request.assert_not_called()
        with patch.object(o,'request',return_value={'remote_host':'cloud'}):
            with self.assertRaises(ValueError):o.run('alias','default','read')
        with patch.object(o,'request',side_effect=[{}, {'done':False,'message':{'content':'partial'}}]),patch.object(o.sys,'stdin',io.StringIO('test')),contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(ValueError):o.run('local','default','read')

    def test_long_common_rules_are_not_silently_truncated(self):
        from kanban.policies import prompt as common_prompt
        from kanban.policy_import import digest
        body='rule '*40000+'END_OF_COMMON_RULES'
        document=dict(version=1,body=body,sha256=digest(body))
        text=common_prompt(document)
        responses=[{}, {'done':True,'message':{'role':'assistant','content':'done'},'prompt_eval_count':40,'eval_count':2}]
        with patch.object(o,'request',side_effect=responses) as request,patch.object(o.sys,'stdin',io.StringIO(text)),contextlib.redirect_stdout(io.StringIO()) as output:
            o.run('local','default','read')
        self.assertEqual(request.call_args_list[1].args[1]['messages'][0]['content'],text)
        self.assertIn('"input_tokens": 40',output.getvalue())
        with patch.object(o,'request',return_value={}) as request,patch.object(o.sys,'stdin',io.StringIO('a'*(o.LIMIT+1))):
            with self.assertRaises(ValueError):o.run('local','default','read')
        self.assertEqual(request.call_count,1)

    def test_quota_classification_requires_structured_error(self):
        self.assertEqual(execution_errors.classify({'type':'error','error':{'code':'insufficient_quota'}}),'quota')
        self.assertEqual(execution_errors.classify({'type':'error','error':{'type':'rate_limit_error'}}),'rate_limit')
        self.assertIsNone(execution_errors.classify({'type':'error','message':'quota exceeded','status':429}))
        self.assertIsNone(execution_errors.classify({'type':'assistant','content':'usage_limit_reached'}))


class ContextTests(unittest.TestCase):
    """What is asked of Ollama so that neither the prompt nor the answer is cut without notice."""
    def drive(self,prompt,answers,maximum=40960,mode='read',folder=None):
        asked=[]
        def request(path,body,port=11434):
            if path=='/api/show':return {'capabilities':['tools'],'model_info':{'qa.context_length':maximum} if maximum else {}}
            asked.append(json.loads(json.dumps(body)));answer=answers[min(len(asked),len(answers))-1]
            if isinstance(answer,Exception):raise answer
            return answer
        with patch.object(o,'request',request),patch.object(o.sys,'stdin',io.StringIO(prompt)),contextlib.redirect_stdout(io.StringIO()) as output:
            if folder:
                with patch.object(o.Path,'cwd',return_value=Path(folder)):o.run('local','default',mode)
            else:o.run('local','default',mode)
        return asked,output.getvalue()
    def answer(self,text='done',**extra):
        return dict({'done':True,'done_reason':'stop','message':{'role':'assistant','content':text},'prompt_eval_count':100,'eval_count':10},**extra)

    def test_the_context_follows_the_prompt_and_a_cut_is_refused(self):
        asked,_=self.drive('short',[self.answer()])
        self.assertEqual((asked[0]['options'],asked[0]['truncate'],asked[0]['shift'],asked[0]['stream']),({'num_ctx':o.CONTEXT},False,False,True))
        asked,_=self.drive('x'*50000,[self.answer()])
        self.assertEqual(asked[0]['options']['num_ctx'],40960)   # never more than the model can read
        asked,_=self.drive('x'*50000,[self.answer()],maximum=None)
        self.assertEqual(asked[0]['options']['num_ctx'],65536)

    def test_a_denser_prompt_than_expected_is_sent_again_with_room(self):
        asked,_=self.drive('dense',[o.TooLong('no room',20000),self.answer()])
        self.assertEqual([b['options']['num_ctx'] for b in asked],[16384,32768])

    def test_a_prompt_beyond_the_model_says_so(self):
        with self.assertRaisesRegex(ValueError,'컨텍스트가 더 큰 모델'):self.drive('dense',[o.TooLong('no room',90000)])

    def test_an_answer_cut_at_the_limit_is_not_a_result(self):
        cut=self.answer('half',done_reason='length')
        asked,output=self.drive('go',[cut,self.answer('whole')])
        self.assertEqual([b['options']['num_ctx'] for b in asked],[16384,32768])
        self.assertNotIn('half',output);self.assertIn('whole',output)
        self.assertIn('"input_tokens": 200',output)   # the discarded attempt was also used
        with self.assertRaisesRegex(ValueError,'끊겼습니다'):self.drive('go',[cut])
        with self.assertRaisesRegex(ValueError,'끊겼습니다'):self.drive('go',[cut],maximum=None)   # gives up instead of growing on

    def test_a_file_that_does_not_fit_is_refused_to_the_model(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/'big.txt').write_text('x'*200000)
            call=self.answer('');call['message']['tool_calls']=[{'function':{'name':'read_file','arguments':{'path':'big.txt'}}}]
            asked,output=self.drive('read',[call,self.answer('finished')],folder=folder)
        self.assertIn('too large for the remaining context',asked[1]['messages'][-1]['content'])
        self.assertIn('turn.completed',output)


class StreamTests(unittest.TestCase):
    """The real HTTP path against a local stand-in for Ollama."""
    def serve(self,reply):
        class Handler(BaseHTTPRequestHandler):
            protocol_version='HTTP/1.1'
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                try:reply(self)
                except OSError:pass
            def piece(self,value):
                data=json.dumps(value).encode()+b'\n';self.wfile.write(b'%x\r\n'%len(data)+data+b'\r\n');self.wfile.flush()
            def begin(self):
                self.send_response(200);self.send_header('Transfer-Encoding','chunked');self.end_headers()
            def log_message(self,*_):pass
        server=HTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        return server.server_address[1]
    def ask(self,port,stream=True):return o.request('/api/chat',{'stream':stream},port)

    def test_pieces_are_joined_however_long_the_whole_takes(self):
        def reply(h):
            h.begin()
            for message in ({'role':'assistant','content':'','thinking':'음'},{'content':'안'},{'content':'녕'},{'content':'','tool_calls':[{'function':{'name':'list_files','arguments':{}}}]}):
                h.piece({'message':message,'done':False});time.sleep(.15)
            h.piece({'message':{'role':'assistant','content':''},'done':True,'done_reason':'stop','prompt_eval_count':5,'eval_count':4})
            h.wfile.write(b'0\r\n\r\n')
        with patch.object(o,'IDLE',.4),patch.object(o,'FIRST',.4):value=self.ask(self.serve(reply))   # 0.6 seconds in all
        self.assertEqual((value['message']['content'],value['message']['thinking'],len(value['message']['tool_calls'])),('안녕','음',1))
        self.assertEqual((value['done_reason'],value['prompt_eval_count']),('stop',5))

    def test_silence_ends_the_wait(self):
        def reply(h):h.begin();h.piece({'message':{'content':'a'},'done':False});time.sleep(1)
        with patch.object(o,'IDLE',.2),self.assertRaisesRegex(ValueError,'응답이 없어'):self.ask(self.serve(reply))
        with patch.object(o,'FIRST',.2),self.assertRaisesRegex(ValueError,'응답이 없어'):self.ask(self.serve(lambda h:time.sleep(1)))

    def test_a_broken_or_refused_answer_is_an_error(self):
        def cut(h):h.begin();h.piece({'message':{'content':'half'},'done':False});h.wfile.write(b'0\r\n\r\n')
        with self.assertRaisesRegex(ValueError,'완료 응답'):self.ask(self.serve(cut))
        def failing(h):h.begin();h.piece({'error':'out of memory'})
        with self.assertRaisesRegex(ValueError,'out of memory'):self.ask(self.serve(failing))
        def refuse(h):
            data=json.dumps({'error':'request (19340 tokens) exceeds the available context size (4096 tokens), try increasing it'}).encode()
            h.send_response(400);h.send_header('Content-Length',str(len(data)));h.end_headers();h.wfile.write(data)
        with self.assertRaises(o.TooLong) as caught:self.ask(self.serve(refuse))
        self.assertEqual(caught.exception.tokens,19340)
        self.assertIsInstance(o.failure({'error':'the prompt is longer than the context length currently available to the model; shorten the prompt'}),o.TooLong)
        self.assertNotIsInstance(o.failure({'error':'model not found'}),o.TooLong)
        server=HTTPServer(('127.0.0.1',0),BaseHTTPRequestHandler);port=server.server_address[1];server.server_close()
        with self.assertRaisesRegex(ValueError,'연결하지 못했습니다'):self.ask(port)


if __name__=='__main__':unittest.main()

import contextlib
import io
import json
from pathlib import Path
import tempfile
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

if __name__=='__main__':unittest.main()

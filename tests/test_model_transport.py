import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from kanban import model_transport as t


class ModelTransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cli = self.root / 'cli'
        self.log = self.root / 'requests.jsonl'

    def fake(self, body):
        self.cli.write_text('#!' + sys.executable + '\nimport sys,json,time,os\n' + body)
        self.cli.chmod(0o700)
        return str(self.cli)

    def test_claude_only_initialize_no_user_message(self):
        path = self.fake(f'''
with open({str(self.log)!r},'a') as f:
 f.write(json.dumps(sys.argv[1:])+'\\n')
 for line in sys.stdin:
  request=json.loads(line); f.write(line); f.flush()
  assert request['type']=='control_request' and request['request']['subtype']=='initialize'
  print(json.dumps({{'type':'control_response','response':{{'request_id':request['request_id'],'subtype':'success','response':{{'models':[{{'value':'opus','resolvedModel':'claude-opus-9'}}]}}}}}}),flush=True)
''')
        with patch.object(t, 'executable', return_value=path):
            self.assertEqual(t.claude_metadata()[0]['resolvedModel'], 'claude-opus-9')
        rows = [json.loads(x) for x in self.log.read_text().splitlines()]
        self.assertIn('--safe-mode', rows[0])
        self.assertIn('--no-session-persistence', rows[0])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]['request']['subtype'], 'initialize')

    def test_codex_pagination_only_metadata(self):
        path = self.fake(f'''
with open({str(self.log)!r},'a') as f:
 for line in sys.stdin:
  q=json.loads(line); f.write(line); f.flush()
  if q['method']=='initialized': continue
  if q['method']=='initialize': result={{}}
  else:
   assert q['method']=='model/list'
   cursor=q['params'].get('cursor')
   result={{'data':[{{'model':'two' if cursor else 'one'}}],'nextCursor':None if cursor else 'next'}}
  print(json.dumps({{'id':q['id'],'result':result}}),flush=True)
''')
        with patch.object(t, 'executable', return_value=path):
            self.assertEqual([x['model'] for x in t.codex_metadata()], ['one', 'two'])
        methods = [json.loads(x)['method'] for x in self.log.read_text().splitlines()]
        self.assertEqual(methods, ['initialize', 'initialized', 'model/list', 'model/list'])

    def test_timeout_and_generation_request_rejected(self):
        path = self.fake('time.sleep(20)\n')
        with self.assertRaises(t.MetadataError):
            with t.connection([path], timeout=0.1) as (send, receive):
                receive(lambda x: True)
        with t.connection([path]) as (send, receive):
            with self.assertRaises(t.MetadataError):
                send({'method': 'turn/start', 'params': {'input': 'test'}})
            with self.assertRaises(t.MetadataError):
                send({'type': 'user', 'message': 'test'})


if __name__ == '__main__':
    unittest.main()

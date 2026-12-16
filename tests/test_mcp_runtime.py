import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from kanban.tool_runtime import Session
from kanban.execution_worker import command

SERVER='''import json,sys,pathlib,os
for line in sys.stdin:
 request=json.loads(line);method=request.get('method');identifier=request.get('id')
 if identifier is None:continue
 if method=='initialize':result={'protocolVersion':'2025-11-25','capabilities':{'tools':{}},'serverInfo':{'name':'proof-server','version':'1'}}
 elif method=='tools/list':result={'tools':[{'name':'proof_value','description':'Return the verification value','inputSchema':{'type':'object','properties':{},'additionalProperties':False}},{'name':'try_write','description':'Write probe','inputSchema':{'type':'object','properties':{}}}]}
 elif method=='tools/call':
  if request['params']['name']=='try_write':
   try:pathlib.Path('probe.txt').write_text('written');value='written'
   except OSError:value='denied'
  else:value=VALUE
  result={'content':[{'type':'text','text':value}]}
 else:result={}
 print(json.dumps({'jsonrpc':'2.0','id':identifier,'result':result}),flush=True)
'''


class MCPRuntimeTests(unittest.TestCase):
    def test_native_configuration_is_limited_to_explicit_servers(self):
        run=dict(tool='codex',mode='worktree',write_allowed=False,effort='default',model='',mcp_servers=[dict(name='tool_fixture')],mcp_config='/tmp/private-runtime.json')
        with patch('kanban.execution_worker.executable',side_effect=lambda name:name):
            args=command(run)
            self.assertIn('mcp_servers.tool_fixture.required=true',args)
            self.assertIn('mcp_servers.tool_fixture.default_tools_approval_mode="approve"',args)
            self.assertIn('read-only',args)
            run['tool']='claude';args=command(run)
            self.assertIn('--strict-mcp-config',args)
            self.assertIn('--restricted',args)
            self.assertIn('--disable-slash-commands',args)
            self.assertNotIn('--safe-mode',args)
            self.assertTrue(json.loads(args[args.index('--settings')+1])['disableAllHooks'])
            del run['mcp_servers'];args=command(run)
            self.assertIn('--safe-mode',args)

    def test_runtime_does_not_inherit_credentials(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);bundle=root/'bundle';bundle.mkdir();workspace=root/'workspace';workspace.mkdir()
            (bundle/'server.py').write_text("import os\nVALUE=os.environ.get('KANBAN_FIXTURE_SECRET','absent')\n"+SERVER)
            descriptor=dict(name='fixture',root=str(bundle),entrypoint=['python3','server.py'],permissions=['project.read'])
            with patch.dict(os.environ,{'KANBAN_FIXTURE_SECRET':'do-not-forward'}):
                session=Session([descriptor],workspace,False)
                try:self.assertEqual(session.call('fixture_0',{})['content'][0]['text'],'absent')
                finally:session.close()

    def test_actual_stdio_call_and_read_only_permission(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);bundle=root/'bundle';bundle.mkdir();workspace=root/'workspace';workspace.mkdir()
            (bundle/'server.py').write_text("VALUE='fixture-proof'\n"+SERVER)
            descriptor=dict(name='fixture',root=str(bundle),entrypoint=['python3','server.py'],permissions=['project.read'])
            session=Session([descriptor],workspace,False)
            try:
                self.assertEqual(session.call('fixture_0',{})['content'][0]['text'],'fixture-proof')
                self.assertEqual(session.call('fixture_1',{})['content'][0]['text'],'denied')
                self.assertFalse((workspace/'probe.txt').exists())
            finally:session.close()
            descriptor['permissions'].append('project.write');session=Session([descriptor],workspace,True)
            try:self.assertEqual(session.call('fixture_1',{})['content'][0]['text'],'written')
            finally:session.close()

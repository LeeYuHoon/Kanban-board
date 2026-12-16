import json
import subprocess
import sys
import unittest
from kanban.mcp_probe import inspect

SERVER='''
import json,sys
for line in sys.stdin:
 value=json.loads(line);method=value['method']
 if method=='initialize':result={'protocolVersion':'2025-11-25','capabilities':{'tools':{}},'serverInfo':{'name':'fixture','version':'1'}}
 elif method=='notifications/initialized':continue
 elif method=='tools/list':result={'tools':[{'name':'read_demo','inputSchema':{'type':'object'}}]}
 else:raise RuntimeError('Unexpected request')
 print(json.dumps({'jsonrpc':'2.0','id':value['id'],'result':result}),flush=True)
'''
class MCPProbeTests(unittest.TestCase):
    def process(self,source):
        process=subprocess.Popen([sys.executable,'-u','-c',source],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        def close():
            process.kill();process.wait();process.stdin.close();process.stdout.close()
        self.addCleanup(close);return process
    def test_initialization_and_tools_without_invocation(self):
        result=inspect(self.process(SERVER));self.assertEqual(result['tools'],['read_demo'])
    def test_unsupported_protocol_is_not_supported(self):
        with self.assertRaises(ValueError):inspect(self.process(SERVER.replace('2025-11-25','unknown')))
    def test_missing_server_info_is_not_a_valid_connection(self):
        with self.assertRaisesRegex(ValueError,'serverInfo'):
            inspect(self.process(SERVER.replace(",'serverInfo':{'name':'fixture','version':'1'}",'')))
    def test_deadline(self):
        with self.assertRaises(TimeoutError):inspect(self.process('import time;time.sleep(10)'),timeout=.05)
    def test_malformed_response(self):
        with self.assertRaises(ValueError):inspect(self.process('print("not-json",flush=True)'))

"""Bounded MCP stdio client used by the local model execution adapter."""
import json
import os
import selectors
import time
from .mcp_probe import VERSIONS


class Client:
    def __init__(self,process,timeout=15):
        self.process=process;self.timeout=timeout;self.counter=0;self.buffer=bytearray()
        os.set_blocking(process.stdout.fileno(),False);os.set_blocking(process.stdin.fileno(),False)
        self.selector=selectors.DefaultSelector();self.selector.register(process.stdout,selectors.EVENT_READ)
        try:
            result=self.request('initialize',dict(protocolVersion='2025-11-25',capabilities={},clientInfo={'name':'kanban-runtime','version':'1'}))
            if result.get('protocolVersion') not in VERSIONS or not isinstance(result.get('capabilities'),dict) or 'tools' not in result['capabilities']:raise ValueError('Unsupported MCP protocol or capability')
            info=result.get('serverInfo')
            if not isinstance(info,dict) or any(not isinstance(info.get(key),str) or not info[key] for key in ('name','version')):raise ValueError('MCP initialization requires serverInfo name/version')
            self.send(dict(jsonrpc='2.0',method='notifications/initialized'),time.monotonic()+timeout)
        except Exception:
            self.close();raise
    def close(self):self.selector.close()
    def send(self,value,deadline):
        data=(json.dumps(value)+'\n').encode()
        if len(data)>256*1024:raise ValueError('MCP request exceeds 256KiB')
        with selectors.DefaultSelector() as writable:
            writable.register(self.process.stdin,selectors.EVENT_WRITE)
            while data:
                remaining=deadline-time.monotonic()
                if remaining<=0 or not writable.select(remaining):raise TimeoutError('MCP input timeout')
                try:sent=os.write(self.process.stdin.fileno(),data)
                except BlockingIOError:continue
                data=data[sent:]
    def request(self,method,params):
        self.counter+=1;identifier=self.counter;deadline=time.monotonic()+self.timeout;total=0
        self.send(dict(jsonrpc='2.0',id=identifier,method=method,params=params),deadline)
        while True:
            if b'\n' in self.buffer:
                line,_,rest=self.buffer.partition(b'\n');self.buffer[:]=rest
                if not line.strip():continue
                message=json.loads(line)
                if not isinstance(message,dict) or message.get('jsonrpc')!='2.0':raise ValueError('Invalid MCP response')
                if 'method' in message:
                    if 'id' in message:self.send(dict(jsonrpc='2.0',id=message['id'],error=dict(code=-32601,message='Client requests disabled')),deadline)
                    continue
                if message.get('id')!=identifier:continue
                if 'error' in message:raise ValueError('MCP server rejected '+method)
                result=message.get('result')
                if not isinstance(result,dict):raise ValueError('Invalid MCP result')
                return result
            remaining=deadline-time.monotonic()
            if remaining<=0 or not self.selector.select(remaining):raise TimeoutError('MCP response timeout')
            chunk=os.read(self.process.stdout.fileno(),16384)
            if not chunk:raise ValueError('MCP server exited')
            total+=len(chunk)
            if total>256*1024:raise ValueError('MCP response exceeds 256KiB')
            self.buffer.extend(chunk)
    def tools(self):
        result=[];cursor=None;seen=set();names=set()
        for _ in range(20):
            page=self.request('tools/list',{'cursor':cursor} if cursor else {})
            if not isinstance(page.get('tools'),list):raise ValueError('Invalid MCP tool list')
            for tool in page['tools']:
                if not isinstance(tool,dict) or not isinstance(tool.get('name'),str) or not 1<=len(tool['name'])<=80 or tool['name'] in names or not isinstance(tool.get('inputSchema'),dict) or tool['inputSchema'].get('type')!='object':raise ValueError('Invalid or duplicate MCP tool schema')
                names.add(tool['name']);result.append(tool)
                if len(result)>100:raise ValueError('MCP tool count exceeds 100')
            cursor=page.get('nextCursor')
            if not cursor:return result
            if not isinstance(cursor,str) or cursor in seen:raise ValueError('Repeated MCP cursor')
            seen.add(cursor)
        raise ValueError('MCP pagination limit')
    def call(self,name,arguments):
        if not isinstance(arguments,dict):raise ValueError('MCP arguments must be an object')
        result=self.request('tools/call',dict(name=name,arguments=arguments))
        if not isinstance(result.get('content'),list):raise ValueError('Invalid MCP tool result')
        return result

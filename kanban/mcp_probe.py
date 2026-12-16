"""Bounded stdio discovery for MCP handshake versions; never calls a server tool.
Protocol reference: https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle
"""
import json
import os
import selectors
import time

VERSIONS={'2025-11-25','2025-06-18','2025-03-26','2024-11-05'}


def inspect(process,timeout=10):
    deadline=time.monotonic()+timeout
    selector=selectors.DefaultSelector();selector.register(process.stdout,selectors.EVENT_READ)
    buffer=bytearray();total=0;counter=0
    def send(message):
        process.stdin.write((json.dumps(message)+'\n').encode());process.stdin.flush()
    def request(method,params):
        nonlocal counter,total
        counter+=1;identifier=counter
        send(dict(jsonrpc='2.0',id=identifier,method=method,params=params))
        while True:
            if b'\n' in buffer:
                line,_,rest=buffer.partition(b'\n');buffer[:]=rest
                if not line.strip():continue
                value=json.loads(line)
                if not isinstance(value,dict) or value.get('jsonrpc')!='2.0':raise ValueError('MCP JSON-RPC 응답 형식 오류')
                if 'method' in value:
                    if 'id' in value:send(dict(jsonrpc='2.0',id=value['id'],error={'code':-32601,'message':'Client capability unavailable'}))
                    continue
                if value.get('id')!=identifier:continue
                if 'error' in value:raise ValueError('MCP 서버가 요청을 거부했습니다.')
                result=value.get('result')
                if not isinstance(result,dict):raise ValueError('MCP 결과 형식 오류')
                return result
            remaining=deadline-time.monotonic()
            if remaining<=0 or not selector.select(remaining):raise TimeoutError('MCP 연결 시험 시간 초과')
            chunk=os.read(process.stdout.fileno(),16384)
            if not chunk:raise ValueError('MCP 서버가 응답 전에 종료되었습니다.')
            total+=len(chunk)
            if total>256*1024:raise ValueError('MCP 응답이 256KiB를 넘었습니다.')
            buffer.extend(chunk)
    try:
        initialized=request('initialize',dict(protocolVersion='2025-11-25',capabilities={},clientInfo={'name':'kanban-connection-check','version':'1'}))
        if initialized.get('protocolVersion') not in VERSIONS:raise ValueError('지원하지 않는 MCP 프로토콜 버전입니다.')
        if not isinstance(initialized.get('capabilities'),dict) or 'tools' not in initialized['capabilities']:raise ValueError('MCP 도구 기능이 선언되지 않았습니다.')
        info=initialized.get('serverInfo')
        if not isinstance(info,dict) or any(not isinstance(info.get(key),str) or not info[key] for key in ('name','version')):raise ValueError('MCP serverInfo name/version is required.')
        send(dict(jsonrpc='2.0',method='notifications/initialized'))
        names=[];cursor=None;seen=set()
        for _ in range(20):
            result=request('tools/list',{'cursor':cursor} if cursor else {})
            tools=result.get('tools')
            if not isinstance(tools,list):raise ValueError('MCP tools/list 형식 오류')
            for tool in tools:
                if not isinstance(tool,dict) or not isinstance(tool.get('name'),str) or not isinstance(tool.get('inputSchema'),dict) or tool['inputSchema'].get('type')!='object':raise ValueError('MCP 도구 스키마 오류')
                names.append(tool['name'])
            cursor=result.get('nextCursor')
            if not cursor:return {'protocol':initialized['protocolVersion'],'tools':names}
            if not isinstance(cursor,str) or cursor in seen:raise ValueError('MCP 목록 커서가 순환합니다.')
            seen.add(cursor)
        raise ValueError('MCP 도구 목록이 페이지 한도를 넘었습니다.')
    finally:selector.close()

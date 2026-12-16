"""Reattachable manual terminals, mutually exclusive with automatic workspace writes."""
import base64
import codecs
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid
from .collaboration import Conflict, identifier, detail
from .store import now


def migrate(db):
    db.execute('''CREATE TABLE IF NOT EXISTS workspace_terminals(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,
        directory TEXT NOT NULL,status TEXT NOT NULL,owner TEXT,lease_until REAL NOT NULL DEFAULT 0,created_at TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS terminal_output(seq INTEGER PRIMARY KEY,terminal_id TEXT NOT NULL,text TEXT NOT NULL)''')


class Manager:
    def __init__(self,store):
        self.store=store;self.lock=threading.RLock();self.processes={};self.threads=[];self.closed=False
        with store.connect() as db:db.execute("UPDATE workspace_terminals SET status='interrupted',owner=NULL,lease_until=0 WHERE status='running'")
    def start(self,task_id,owner):
        identifier(owner);task=detail(self.store,task_id)
        if task['archived']:raise ValueError('보관된 작업의 터미널은 열 수 없습니다.')
        with self.lock,self.store.connect() as db:
            if self.closed:raise ValueError('터미널 서비스가 종료 중입니다.')
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM workspace_runs WHERE task_id=? AND status IN ('preparing','running','stopping')",(task_id,)).fetchone():raise Conflict('AI 실행을 먼저 일시정지하세요.')
            flow=db.execute("SELECT status FROM workspace_flows WHERE task_id=? ORDER BY updated_at DESC LIMIT 1",(task_id,)).fetchone()
            if flow and flow['status'] in ('running','waiting_capacity','applying'):raise Conflict('자동 협업을 먼저 일시정지하세요.')
            existing=db.execute("SELECT id FROM workspace_terminals WHERE task_id=? AND status='running'",(task_id,)).fetchone()
            if existing:return self.output(existing[0])
            if db.execute("SELECT COUNT(*) FROM workspace_terminals WHERE status='running'").fetchone()[0]>=4:raise Conflict('터미널은 최대 4개까지 열 수 있습니다.')
            board=db.execute('SELECT directory,device_id FROM boards WHERE id=?',(task['board_id'],)).fetchone()
            if board['device_id']:raise ValueError('원격 터미널은 아직 지원하지 않습니다.')
            run=db.execute("SELECT workspace FROM workspace_runs WHERE task_id=? AND workspace!='' ORDER BY created_at DESC LIMIT 1",(task_id,)).fetchone()
            directory=Path(run[0] if run else board['directory']).resolve(strict=True)
            if directory in (Path('/'),Path.home()) or not directory.is_dir():raise ValueError('터미널 작업 폴더를 확인하세요.')
            terminal=uuid.uuid4().hex
            db.execute('INSERT INTO workspace_terminals VALUES (?,?,?,\'running\',?,?,?)',(terminal,task_id,str(directory),owner,time.time()+30,now()))
        try:
            process=subprocess.Popen([sys.executable,'-m','kanban.terminal_worker',str(directory)],cwd=Path(__file__).resolve().parents[1],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        except OSError:
            with self.store.connect() as db:db.execute("UPDATE workspace_terminals SET status='failed' WHERE id=?",(terminal,))
            raise
        with self.lock:
            self.processes[terminal]=process
            thread=threading.Thread(target=self._read,args=(terminal,process),daemon=True);self.threads.append(thread);thread.start()
        return self.output(terminal)
    def _read(self,terminal,process):
        decoder=codecs.getincrementaldecoder('utf-8')('replace')
        try:
            for line in process.stdout:
                try:text=decoder.decode(base64.b64decode(json.loads(line)['output']))
                except (ValueError,KeyError):continue
                with self.store.connect() as db:
                    db.execute('INSERT INTO terminal_output(terminal_id,text) VALUES (?,?)',(terminal,text))
                    # A bounded tail survives browser reconnect; older output is deliberately pruned.
                    db.execute('DELETE FROM terminal_output WHERE terminal_id=? AND seq NOT IN (SELECT seq FROM terminal_output WHERE terminal_id=? ORDER BY seq DESC LIMIT 128)',(terminal,terminal))
        finally:
            process.wait();process.stdout.close()
            if process.stdin:process.stdin.close()
            with self.store.connect() as db:db.execute("UPDATE workspace_terminals SET status='closed',owner=NULL,lease_until=0 WHERE id=?",(terminal,))
            with self.lock:self.processes.pop(terminal,None)
    def claim(self,terminal,owner):
        identifier(owner)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE');row=db.execute('SELECT status,owner,lease_until FROM workspace_terminals WHERE id=?',(terminal,)).fetchone()
            if not row or row['status']!='running':raise ValueError('실행 중인 터미널이 없습니다.')
            if row['owner']!=owner and row['lease_until']>time.time():raise Conflict('다른 탭이 입력 중입니다. 읽기만 가능합니다.')
            db.execute('UPDATE workspace_terminals SET owner=?,lease_until=? WHERE id=?',(owner,time.time()+30,terminal))
        return self.output(terminal)
    def input(self,terminal,owner,text):
        if not isinstance(text,str) or len(text.encode())>8192:raise ValueError('입력은 8KiB 이하로 보내세요.')
        with self.lock:
            self.claim(terminal,owner)
            process=self.processes.get(terminal)
            if not process:raise ValueError('터미널 연결이 종료되었습니다.')
            try:process.stdin.write((json.dumps({'input':base64.b64encode(text.encode()).decode()})+'\n').encode());process.stdin.flush()
            except (OSError,ValueError):raise ValueError('터미널 입력 연결이 종료되었습니다.') from None
        return {'sent':True}
    def release(self,terminal,owner):
        with self.store.connect() as db:
            db.execute('UPDATE workspace_terminals SET owner=NULL,lease_until=0 WHERE id=? AND owner=?',(terminal,owner))
        return {'released':True}
    def output(self,terminal,after=0):
        if type(after) is not int or after<0:raise ValueError('출력 위치를 확인하세요.')
        with self.store.connect() as db:
            row=db.execute('SELECT id,task_id,directory,status,lease_until,created_at FROM workspace_terminals WHERE id=?',(terminal,)).fetchone()
            if not row:raise ValueError('터미널을 찾을 수 없습니다.')
            events=[dict(r) for r in db.execute('SELECT seq,text FROM terminal_output WHERE terminal_id=? AND seq>? ORDER BY seq LIMIT 128',(terminal,after))]
        return dict(row,events=events,cursor=events[-1]['seq'] if events else after)
    def listing(self,task_id):
        with self.store.connect() as db:return [dict(r) for r in db.execute('SELECT id,directory,status FROM workspace_terminals WHERE task_id=? ORDER BY created_at DESC LIMIT 20',(task_id,))]
    def close(self,terminal,owner):
        with self.lock:
            self.claim(terminal,owner);process=self.processes.get(terminal)
            if process:
                try:process.stdin.write(b'{"close":true}\n');process.stdin.flush()
                except OSError:pass
        return {'closing':True}
    def stop(self):
        with self.lock:
            self.closed=True;processes=list(self.processes.values())
            for process in processes:
                if process.stdin and not process.stdin.closed:process.stdin.close()
        for process in processes:
            try:process.wait(timeout=4)
            except subprocess.TimeoutExpired:process.kill();process.wait()
        for thread in self.threads:thread.join(timeout=5)

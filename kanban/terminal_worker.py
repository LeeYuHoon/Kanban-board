"""PTY supervisor: loss of parent input closes the shell process group."""
import base64
import fcntl
import json
import os
import pty
import selectors
import signal
import struct
import subprocess
import sys
import termios


def main(directory):
    def controlling_terminal():
        os.setsid();fcntl.ioctl(0,termios.TIOCSCTTY,0)
    master,slave=pty.openpty();shell=subprocess.Popen(['/bin/zsh','-f','+m'],cwd=directory,stdin=slave,stdout=slave,stderr=slave,preexec_fn=controlling_terminal)
    os.close(slave);selector=selectors.DefaultSelector();selector.register(master,selectors.EVENT_READ);selector.register(sys.stdin.buffer,selectors.EVENT_READ)
    pending=bytearray()
    try:
        while shell.poll() is None:
            for key,_ in selector.select(.5):
                if key.fileobj==master:
                    try:chunk=os.read(master,8192)
                    except OSError:return
                    if not chunk:return
                    print(json.dumps({'output':base64.b64encode(chunk).decode()}),flush=True)
                else:
                    chunk=os.read(sys.stdin.fileno(),8192)
                    if not chunk:return
                    pending.extend(chunk)
                    if len(pending)>100000:return
                    while b'\n' in pending:
                        line,_,rest=pending.partition(b'\n');pending[:]=rest;value=json.loads(line)
                        if value.get('close'):return
                        if 'input' in value:os.write(master,base64.b64decode(value['input'],validate=True))
                        if 'size' in value:
                            rows,cols=value['size'];fcntl.ioctl(master,termios.TIOCSWINSZ,struct.pack('HHHH',rows,cols,0,0))
    finally:
        selector.close();os.close(master)
        try:os.killpg(shell.pid,signal.SIGHUP)
        except ProcessLookupError:pass
        try:shell.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:os.killpg(shell.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            shell.wait()
if __name__=='__main__':main(sys.argv[1])

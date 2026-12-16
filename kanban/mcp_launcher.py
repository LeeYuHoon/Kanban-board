"""Stdio proxy: parent EOF/signals terminate the entire sandboxed server group."""
import json
import os
import selectors
import signal
import sys
from pathlib import Path
if not __package__:
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from kanban.tool_runtime import launch


def main():
    config=json.loads(open(sys.argv[1]).read());descriptor=config['servers'][int(sys.argv[2])]
    import tempfile
    with tempfile.TemporaryDirectory(prefix='kanban-mcp-server-') as temporary:
        process=launch(descriptor,config['workspace'],config['write'],temporary,new_session=True)
        pid_file=Path(sys.argv[1]).parent/('server-'+sys.argv[2]+'.pid')
        pid_file.write_text(str(process.pid))
        def stop(*_):
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            raise SystemExit(0)
        signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
        selector=selectors.DefaultSelector();selector.register(sys.stdin.buffer,selectors.EVENT_READ,'input');selector.register(process.stdout,selectors.EVENT_READ,'output')
        try:
            while True:
                for key,_ in selector.select():
                    chunk=os.read(key.fileobj.fileno(),16384)
                    if not chunk:return
                    if key.data=='input':process.stdin.write(chunk);process.stdin.flush()
                    else:sys.stdout.buffer.write(chunk);sys.stdout.buffer.flush()
        finally:
            selector.close()
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            process.wait()
            pid_file.unlink(missing_ok=True)


if __name__=='__main__':main()

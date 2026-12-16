"""Keep a polling thread alive: one failed round is reported, the next one runs as usual."""
import sys


def guarded(name, step):
    try:
        step()
    except Exception as exc:
        print(name, 'poll error:', repr(exc), file=sys.stderr, flush=True)

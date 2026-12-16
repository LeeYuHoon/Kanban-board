"""Browser capability issued only by the local launcher; no account/password service."""
import json
import os
import secrets
from http.cookies import SimpleCookie, CookieError
from pathlib import Path


class Access:
    def __init__(self, path=None, port=None):
        self.token = secrets.token_urlsafe(32)
        self.session = secrets.token_urlsafe(32)
        self.path = Path(path) if path else None
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'w') as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump({'token': self.token, 'port': port}, stream)
            self.session = self._kept_session(self.path.with_name(self.path.stem + '-session.json'))

    def _kept_session(self, path):
        """A browser opened by the launcher stays allowed across server restarts: the session
        secret is kept in an owner-only file beside the launcher token. Deleting it revokes every browser."""
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd) as stream:
                owner_only = not os.fstat(stream.fileno()).st_mode & 0o077 and os.fstat(stream.fileno()).st_uid == os.getuid()
                kept = json.load(stream).get('session')
            if owner_only and isinstance(kept, str) and len(kept) >= 32:
                return kept
        except (OSError, ValueError, AttributeError):
            pass
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w') as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump({'session': self.session}, stream)
        return self.session

    def exchange(self, token):
        if not isinstance(token, str) or not secrets.compare_digest(token, self.token):
            raise PermissionError('실행 권한이 만료되었습니다. ./kanban open으로 다시 여세요.')
        return 'kanban_execution=' + self.session + '; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000'

    def allowed(self, header):
        try:
            cookies = SimpleCookie(header or '')
            value = cookies.get('kanban_execution')
            return bool(value and secrets.compare_digest(value.value, self.session))
        except (ValueError, TypeError, CookieError):
            return False

"""접속 인증. 비밀번호 하나로 로그인하고 서명된 세션 쿠키를 발급한다.

JAVIS_PASSWORD가 설정되지 않으면 인증 없이 동작하며, 이 경우 서버는 로컬(127.0.0.1)에만
바인딩할 수 있다. 휴대폰 등 외부 기기에서 접속하려면 반드시 비밀번호를 설정해야 한다.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque

COOKIE_NAME = "javis_session"
SESSION_TTL = 30 * 86400


def _sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_token(secret: str, ttl: int = SESSION_TTL) -> str:
    payload = f"{int(time.time()) + ttl}.{secrets.token_hex(8)}"
    return f"{payload}.{_sign(secret, payload)}"


def verify_token(secret: str, token: str | None) -> bool:
    if not token or token.count(".") != 2:
        return False
    expiry, nonce, sig = token.split(".")
    if not hmac.compare_digest(sig, _sign(secret, f"{expiry}.{nonce}")):
        return False
    try:
        return int(expiry) > time.time()
    except ValueError:
        return False


def check_password(expected: str, given: str) -> bool:
    return hmac.compare_digest(expected.encode(), (given or "").encode())


class LoginLimiter:
    """IP별 로그인 실패 횟수 제한 (기본 5분에 5회)."""

    def __init__(self, max_failures: int = 5, window: int = 300):
        self.max_failures = max_failures
        self.window = window
        self._failures: dict[str, deque] = defaultdict(deque)

    def _trim(self, ip: str) -> deque:
        q = self._failures[ip]
        cutoff = time.time() - self.window
        while q and q[0] < cutoff:
            q.popleft()
        return q

    def blocked(self, ip: str) -> bool:
        return len(self._trim(ip)) >= self.max_failures

    def fail(self, ip: str) -> None:
        self._trim(ip).append(time.time())

    def reset(self, ip: str) -> None:
        self._failures.pop(ip, None)

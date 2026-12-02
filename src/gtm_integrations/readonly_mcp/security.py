"""Sign-in check, secret scrubbing and the audit log for the MCP server."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from typing import Any, Callable, Dict, FrozenSet, Iterable, Optional

# Keys never returned, whatever a tool produces.
SECRET_KEYS = frozenset({"api_key", "access_token", "refresh_token", "dashboard_token",
                         "webhook_secret", "password"})

# Values that look like credentials are masked even inside free text.
SECRET_PATTERNS = (
    re.compile(r"\b(sk|pk|rk)[-_][A-Za-z0-9_-]{12,}"),
    re.compile(r"\bgtmk_[A-Za-z0-9_-]{12,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{12,}=*"),
)
REDACTED = "[redacted]"


def scrub(value: Any) -> Any:
    """Return a copy with secret keys dropped and secret-looking strings masked."""
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items() if k.lower() not in SECRET_KEYS}
    if isinstance(value, (list, tuple)):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        for pattern in SECRET_PATTERNS:
            value = pattern.sub(REDACTED, value)
    return value


def allowed_emails_from_env(name: str = "MCP_ALLOWED_EMAILS") -> FrozenSet[str]:
    """Comma-separated allowlist. Empty means nobody is allowed."""
    raw = os.environ.get(name, "")
    return frozenset(e.strip().lower() for e in raw.split(",") if e.strip())


class AccessTokens:
    """OAuth-style access tokens: stored as hashes, short-lived, tied to an email.

    In production the token comes from a Google sign-in. Here :meth:`issue` stands in for
    that step. A live token is still refused if its email is not on the allowlist, so
    removing someone from the list cuts access without waiting for expiry.
    """

    def __init__(self, allowlist: Iterable[str], ttl_s: int = 3600,
                 clock: Callable[[], float] = time.time) -> None:
        self.allowlist = frozenset(e.lower() for e in allowlist)
        self.ttl_s = ttl_s
        self.clock = clock
        self._tokens: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def issue(self, email: str) -> str:
        token = secrets.token_urlsafe(32)
        self._tokens[self._hash(token)] = {"email": email.lower(),
                                           "expires": self.clock() + self.ttl_s}
        return token

    def revoke_all(self) -> None:
        """Kill switch: drop every issued token."""
        self._tokens.clear()

    def check(self, token: Optional[str]) -> Optional[str]:
        """Return the signed-in email for a live, allowed token. Never raises."""
        if not token:
            return None
        grant = self._tokens.get(self._hash(token))
        if not grant or grant["expires"] < self.clock():
            return None
        return grant["email"] if grant["email"] in self.allowlist else None


class AuditLog:
    """One row per tool call: who, which tool, arguments, ok/error, rows, duration."""

    def __init__(self, path: str = ":memory:") -> None:
        self.conn = sqlite3.connect(path, isolation_level=None)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS mcp_calls (at REAL, email TEXT, tool TEXT,"
            " arguments TEXT, ok INTEGER, rows INTEGER, ms INTEGER)")

    def record(self, *, email: str, tool: str, arguments: Dict[str, Any], ok: bool,
               rows: int, ms: int) -> None:
        self.conn.execute("INSERT INTO mcp_calls VALUES (?, ?, ?, ?, ?, ?, ?)",
                          (time.time(), email, tool, json.dumps(scrub(arguments)),
                           int(ok), rows, ms))

    def entries(self) -> list:
        cur = self.conn.execute(
            "SELECT email, tool, arguments, ok, rows FROM mcp_calls ORDER BY rowid")
        return [dict(zip(("email", "tool", "arguments", "ok", "rows"), r)) for r in cur]

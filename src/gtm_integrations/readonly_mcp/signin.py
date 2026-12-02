"""Sign-in for the MCP server, the way a claude.ai custom connector does it.

claude.ai opens the authorize step, the user signs in with Google, and the server only
issues an access token if Google says the email is verified AND it is on the allowlist.
"""

from __future__ import annotations

import secrets
from typing import Dict, Optional, Protocol

from .security import AccessTokens


class IdentityProvider(Protocol):
    def authorize_url(self, state: str) -> str: ...

    def verified_email(self, code: str) -> Optional[str]: ...


class MockGoogleSignIn:
    """Fixture identity provider: maps an authorization code to a verified email."""

    def __init__(self, codes: Dict[str, str]) -> None:
        self.codes = codes

    def authorize_url(self, state: str) -> str:
        return f"https://accounts.example.com/auth?state={state}"

    def verified_email(self, code: str) -> Optional[str]:
        return self.codes.get(code)


class SignInFlow:
    """State nonce in, access token out (or None)."""

    def __init__(self, provider: IdentityProvider, tokens: AccessTokens) -> None:
        self.provider = provider
        self.tokens = tokens
        self._states: set = set()

    def start(self) -> str:
        state = secrets.token_urlsafe(16)
        self._states.add(state)
        return self.provider.authorize_url(state)

    def finish(self, code: str, state: str) -> Optional[str]:
        """Return an access token for an allowed, verified email; None otherwise."""
        if state not in self._states:
            return None
        self._states.discard(state)
        email = (self.provider.verified_email(code) or "").lower()
        if not email or email not in self.tokens.allowlist:
            return None
        return self.tokens.issue(email)

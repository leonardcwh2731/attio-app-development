"""OAuth install flow and encrypted token storage.

Flow: the operator creates a tenant shell, sends the client an install link carrying a
one-time ``state`` nonce, the CRM redirects back with a code, and the callback swaps the
code for a token, encrypts it and binds the workspace to that tenant.
"""

from __future__ import annotations

import base64
import os
import secrets
import urllib.parse
from dataclasses import dataclass
from typing import Optional, Protocol

from .crm import CrmClient
from .store import Store

STATE_MAX_AGE_S = 600  # example values


class TokenCipher(Protocol):
    """Encrypts access tokens at rest."""

    def encrypt(self, plaintext: str) -> str: ...

    def decrypt(self, token: str) -> str: ...


class AesGcmCipher:
    """AES-256-GCM with a random 12-byte nonce per token. Needs ``cryptography``."""

    def __init__(self, key: bytes) -> None:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if len(key) != 32:
            raise ValueError("key must be 32 bytes")
        self._aes = AESGCM(key)

    @classmethod
    def from_env(cls, name: str = "ATTIO_TOKEN_PASSPHRASE") -> AesGcmCipher:
        """Build from a 64-hex-char key held in an env var."""
        return cls(bytes.fromhex(os.environ[name]))

    def encrypt(self, plaintext: str) -> str:
        nonce = os.urandom(12)
        sealed = self._aes.encrypt(nonce, plaintext.encode(), None)
        return base64.b64encode(nonce + sealed).decode()

    def decrypt(self, token: str) -> str:
        raw = base64.b64decode(token)
        return self._aes.decrypt(raw[:12], raw[12:], None).decode()


class DemoCipher:
    """NOT encryption. Base64 only, so the demo runs without ``cryptography``."""

    def encrypt(self, plaintext: str) -> str:
        return "demo:" + base64.b64encode(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        return base64.b64decode(token.split(":", 1)[1]).decode()


def default_cipher() -> TokenCipher:
    """AES-GCM when available (env key, else a fresh process key); demo cipher otherwise."""
    try:
        if os.environ.get("ATTIO_TOKEN_PASSPHRASE"):
            return AesGcmCipher.from_env()
        return AesGcmCipher(os.urandom(32))
    except ImportError:
        return DemoCipher()


class OAuthError(Exception):
    """The install could not be completed. ``code`` is safe to show the user."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class InstallConfig:
    authorize_url: str
    client_id: str
    redirect_uri: str


def start_install(store: Store, tenant_id: str, cfg: InstallConfig) -> str:
    """Return the install link for one tenant, with a single-use state nonce."""
    if store.tenant(tenant_id) is None:
        raise OAuthError("unknown_tenant")
    state = secrets.token_urlsafe(24)
    store.save_state(state, tenant_id)
    query = urllib.parse.urlencode({"client_id": cfg.client_id, "response_type": "code",
                                    "redirect_uri": cfg.redirect_uri, "state": state})
    return f"{cfg.authorize_url}?{query}"


def handle_callback(store: Store, crm: CrmClient, cipher: TokenCipher, *, code: str,
                    state: Optional[str]) -> str:
    """Finish the install. Returns the tenant id the workspace was bound to.

    The state nonce decides the tenant. A workspace already bound to a different tenant
    is refused, so a stray install can never move one client's CRM onto another.
    """
    tenant_id = store.consume_state(state or "", STATE_MAX_AGE_S)
    if tenant_id is None:
        raise OAuthError("invalid_state")
    try:
        grant = crm.exchange_code(code)
    except Exception as exc:
        raise OAuthError("token_exchange_failed") from exc
    owner = store.tenant_by_workspace(grant.workspace_id)
    if owner is not None and owner.tenant_id != tenant_id:
        raise OAuthError("workspace_bound_elsewhere")
    store.bind_workspace(tenant_id, grant.workspace_id, cipher.encrypt(grant.access_token))
    return tenant_id


def access_token_for(store: Store, cipher: TokenCipher, tenant_id: str) -> str:
    """Decrypt a tenant's CRM token for one call. Never cached or logged."""
    tenant = store.tenant(tenant_id)
    if tenant is None or not tenant.encrypted_access_token:
        raise OAuthError("not_connected")
    return cipher.decrypt(tenant.encrypted_access_token)

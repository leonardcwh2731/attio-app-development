"""Google OAuth adapter: who is signing in to the MCP server.

Used by :mod:`gtm_integrations.readonly_mcp.signin`. Only a Google-verified email counts.
"""

from __future__ import annotations

import os
import urllib.parse
from typing import Optional

from ._http import Opener, send

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"


class GoogleSignIn:
    """Real :class:`~gtm_integrations.readonly_mcp.signin.IdentityProvider`."""

    def __init__(self, redirect_uri: str, opener: Optional[Opener] = None) -> None:
        self.client_id = os.environ["GOOGLE_CLIENT_ID"]
        self.client_secret = os.environ["GOOGLE_CLIENT_SECRET"]
        self.redirect_uri = redirect_uri
        self.opener = opener

    def authorize_url(self, state: str) -> str:
        return AUTHORIZE_URL + "?" + urllib.parse.urlencode({
            "client_id": self.client_id, "redirect_uri": self.redirect_uri,
            "response_type": "code", "scope": "openid email", "state": state})

    def verified_email(self, code: str) -> Optional[str]:
        tok = send("POST", TOKEN_URL, opener=self.opener, form={
            "grant_type": "authorization_code", "code": code, "client_id": self.client_id,
            "client_secret": self.client_secret, "redirect_uri": self.redirect_uri})["json"]
        if not tok or not tok.get("access_token"):
            return None
        info = send("GET", USERINFO_URL, opener=self.opener,
                    headers={"Authorization": f"Bearer {tok['access_token']}"})["json"] or {}
        return info.get("email") if info.get("email_verified") else None

"""Attio adapter: OAuth token exchange and the REST API v2 person endpoints.

Attio stores attribute values as lists of typed objects (``{"full_name": ...}``,
``{"email_address": ...}``); this adapter flattens them into the simple person dict the
sync uses, and wraps writes back into Attio's ``{"data": {"values": ...}}`` envelope.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from ..attio_sync.crm import TokenGrant
from ._http import Opener, send

API_BASE = "https://api.attio.com"
AUTHORIZE_URL = "https://app.attio.com/authorize"
TOKEN_URL = "https://app.attio.com/oauth/token"


def _first(values: Dict[str, Any], slug: str, key: str) -> Optional[Any]:
    items = values.get(slug) or []
    return items[0].get(key) if items else None


def flatten_person(record: Dict[str, Any]) -> Dict[str, Any]:
    """Turn an Attio person record into the sync's flat dict."""
    values = record.get("values") or {}
    return {
        "object": "people",
        "record_id": (record.get("id") or {}).get("record_id"),
        "name": _first(values, "name", "full_name"),
        "emails": [v.get("email_address") for v in values.get("email_addresses") or []],
        "linkedin": _first(values, "linkedin", "value"),
        "relationship_type": [v.get("option", {}).get("title")
                              for v in values.get("relationship_type") or []],
        "source": [v.get("option", {}).get("title") for v in values.get("source") or []],
    }


def to_attio_values(values: Dict[str, Any]) -> Dict[str, Any]:
    """Map flat sync values onto Attio attribute slugs."""
    out: Dict[str, Any] = {}
    for key, value in values.items():
        if key == "emails":
            out["email_addresses"] = [{"email_address": e} for e in value]
        elif key == "tracking":
            out["tracking_in_progress"] = "True" if value else "False"  # status attribute
        else:
            out[key] = value
    return out


class AttioClient:
    """Real :class:`~gtm_integrations.attio_sync.crm.CrmClient` for Attio."""

    def __init__(self, client_id: Optional[str] = None, client_secret: Optional[str] = None,
                 redirect_uri: Optional[str] = None, opener: Optional[Opener] = None) -> None:
        self.client_id = client_id or os.environ.get("ATTIO_CLIENT_ID", "")
        self.client_secret = client_secret or os.environ.get("ATTIO_CLIENT_SECRET", "")
        self.redirect_uri = redirect_uri or os.environ.get("ATTIO_REDIRECT_URI", "")
        self.opener = opener

    def _auth(self, token: str) -> Dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def exchange_code(self, code: str) -> TokenGrant:
        res = send("POST", TOKEN_URL, opener=self.opener, form={
            "grant_type": "authorization_code", "code": code, "client_id": self.client_id,
            "client_secret": self.client_secret, "redirect_uri": self.redirect_uri})
        body = res["json"] or {}
        if res["status"] != 200 or not body.get("access_token"):
            raise PermissionError("Attio token exchange failed")
        token = body["access_token"]
        workspace = body.get("workspace_id")
        if not workspace:  # not always in the token response; ask /v2/self
            me = send("GET", f"{API_BASE}/v2/self", headers=self._auth(token),
                      opener=self.opener)["json"] or {}
            workspace = me.get("workspace_id") or (me.get("data") or {}).get("workspace_id")
        scopes: List[str] = (body.get("scope") or "").split()
        return TokenGrant(token, workspace, scopes)

    def fetch_person(self, access_token: str, record_id: str) -> Optional[Dict[str, Any]]:
        res = send("GET", f"{API_BASE}/v2/objects/people/records/{record_id}",
                   headers=self._auth(access_token), opener=self.opener)
        if res["status"] == 404:  # record.* fired for a company or note, not a person
            return None
        if res["status"] != 200:
            raise RuntimeError(f"Attio GET returned {res['status']}")
        return flatten_person((res["json"] or {}).get("data") or {})

    def patch_person(self, access_token: str, record_id: str, values: Dict[str, Any]) -> None:
        res = send("PATCH", f"{API_BASE}/v2/objects/people/records/{record_id}",
                   headers=self._auth(access_token), opener=self.opener,
                   json_body={"data": {"values": to_attio_values(values)}})
        if res["status"] not in (200, 201, 204):
            raise RuntimeError(f"Attio PATCH returned {res['status']}")

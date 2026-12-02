"""CRM client interface and an in-memory mock.

The real adapter is :class:`gtm_integrations.adapters.attio.AttioClient` (Attio REST
API v2). The worker and actions only need four calls, so the interface
is small enough to fake completely in tests and in the demo.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol


@dataclass
class TokenGrant:
    """What the OAuth token endpoint gives back."""

    access_token: str
    workspace_id: str
    scopes: List[str] = field(default_factory=list)


class CrmClient(Protocol):
    """The calls the sync needs from a CRM."""

    def exchange_code(self, code: str) -> TokenGrant:
        """Swap an OAuth authorization code for an access token."""

    def fetch_person(self, access_token: str, record_id: str) -> Optional[Dict[str, Any]]:
        """Return a person record, or None when the record is not a person."""

    def patch_person(self, access_token: str, record_id: str, values: Dict[str, Any]) -> None:
        """Write values onto a person record."""


class MockAttioClient:
    """In-memory stand-in for the Attio adapter. Records are keyed by token per tenant."""

    def __init__(self) -> None:
        self.codes: Dict[str, TokenGrant] = {}
        self.records: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self.patches: List[Dict[str, Any]] = []
        self.fail_patches: set = set()  # record ids whose writes fail (simulated 5xx)

    def add_install(self, code: str, grant: TokenGrant) -> None:
        self.codes[code] = grant
        self.records.setdefault(grant.access_token, {})

    def put_person(self, access_token: str, record: Dict[str, Any]) -> None:
        self.records.setdefault(access_token, {})[record["record_id"]] = copy.deepcopy(record)

    def exchange_code(self, code: str) -> TokenGrant:
        if code not in self.codes:
            raise PermissionError("invalid authorization code")
        return self.codes.pop(code)

    def fetch_person(self, access_token: str, record_id: str) -> Optional[Dict[str, Any]]:
        rec = self.records.get(access_token, {}).get(record_id)
        if rec is None or rec.get("object") != "people":
            return None
        return copy.deepcopy(rec)

    def patch_person(self, access_token: str, record_id: str, values: Dict[str, Any]) -> None:
        rec = self.records.get(access_token, {}).get(record_id)
        if rec is None:
            raise KeyError(record_id)
        if record_id in self.fail_patches:
            raise RuntimeError("CRM returned 500 on write")
        for key, value in values.items():
            rec[key] = value
        self.patches.append({"record_id": record_id, "values": dict(values)})

"""Prospeo adapter: find a verified email from a LinkedIn profile URL.

Optional stand-in, not the production path. In production the Find email button runs the
shared email waterfall: Reverse Contact, then Hunter, each address checked by BounceBan,
all through the Monid gateway.

Billing model: a match costs a credit, a miss is free, so it is a cheap first step.
Only verified, unmasked emails are accepted; a guessed or masked address is a miss.
"""

from __future__ import annotations

import os
from typing import Optional

from ._http import Opener, send

ENRICH_URL = "https://api.prospeo.io/enrich-person"


class ProspeoEmailFinder:
    """Real :class:`~gtm_integrations.attio_sync.providers.EmailFinder`."""

    def __init__(self, api_key: Optional[str] = None, opener: Optional[Opener] = None) -> None:
        self.api_key = api_key or os.environ["PROSPEO_API_KEY"]
        self.opener = opener

    def find(self, name: str, linkedin_url: str) -> Optional[str]:
        res = send("POST", ENRICH_URL, headers={"X-KEY": self.api_key}, opener=self.opener,
                   json_body={"only_verified_email": True,
                              "data": {"linkedin_url": linkedin_url}})
        body = res["json"] or {}
        if res["status"] != 200 or body.get("error"):
            return None
        email = ((body.get("person") or {}).get("email") or {})
        if email.get("status") != "VERIFIED" or email.get("revealed") is False:
            return None
        return email.get("email") or None

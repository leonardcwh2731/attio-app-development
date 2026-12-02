"""Email waterfall through the Monid gateway: the production path of the Find email button.

Order: Reverse Contact (keyed on the LinkedIn URL), then Hunter (name + company domain). Every
address either one returns is checked by BounceBan, and only a BounceBan "good" verdict
counts. "risky" (often a catch-all domain) and "bad" both fall through to the next step.

Monid is one key and one endpoint in front of many providers: POST ``/v1/run`` with
``{provider, endpoint, input}``. A slow provider answers with a run id that is polled at
``/v1/runs/<id>``. The HTTP status mirrors the provider, so a 404 inside a finished run is a
normal "no match", not an error.

Billing model: Reverse Contact and Hunter charge only when they find an address; BounceBan
charges per check.
"""

from __future__ import annotations

import os
import time
import uuid
from typing import Any, Callable, Dict, Optional

from ._http import Opener, send

BASE_URL = "https://api.monid.ai"
TERMINAL = ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT")


class MonidEmailWaterfall:
    """Real :class:`~attio_app.providers.EmailFinder`."""

    def __init__(self, api_key: Optional[str] = None, opener: Optional[Opener] = None,
                 sleep: Callable[[float], None] = time.sleep, poll_limit: int = 45) -> None:
        self.api_key = api_key or os.environ["MONID_API_KEY"]
        self.opener = opener
        self.sleep = sleep
        self.poll_limit = poll_limit

    def _run(self, provider: str, endpoint: str, *, body: Optional[Dict[str, Any]] = None,
             query: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """Run one provider call to completion. Returns the payload, or None on any miss."""
        auth = {"Authorization": f"Bearer {self.api_key}"}
        inp: Dict[str, Any] = {}
        if body:
            inp["body"] = body
        if query:
            inp["queryParams"] = query
        res = send("POST", f"{BASE_URL}/v1/run", opener=self.opener,
                   headers={**auth, "idempotency-key": str(uuid.uuid4())},
                   json_body={"provider": provider, "endpoint": endpoint, "input": inp})
        run = res["json"] or {}
        polls = 0
        while run.get("runId") and run.get("status") not in TERMINAL and polls < self.poll_limit:
            self.sleep(2.0)
            polls += 1
            run = send("GET", f"{BASE_URL}/v1/runs/{run['runId']}", opener=self.opener,
                       headers=auth)["json"] or {}
        if run.get("status") != "COMPLETED":
            return None
        if int((run.get("providerResponse") or {}).get("httpStatus") or 0) != 200:
            return None
        out = run.get("output") or {}
        return out.get("data") if isinstance(out.get("data"), dict) else out

    def reverse_contact(self, name: str, linkedin_url: str, domain: str) -> Optional[str]:
        first, _, last = name.partition(" ")
        body = {"emailType": "professional", "url": linkedin_url, "firstName": first,
                "lastName": last, "companyDomain": domain}
        data = self._run("reversecontact", "/v2/contact/email",
                         body={k: v for k, v in body.items() if v}) or {}
        for item in data.get("result") or []:
            if item.get("type") == "professional" and item.get("value"):
                return str(item["value"]).strip().lower()
        return None

    def hunter(self, name: str, domain: str) -> Optional[str]:
        if not domain:
            return None
        first, _, last = name.partition(" ")
        data = self._run("hunterio", "/email-finder",
                         query={"domain": domain, "first_name": first, "last_name": last}) or {}
        return str(data.get("email") or "").strip().lower() or None

    def bounceban_good(self, email: str) -> bool:
        data = self._run("anyapi", "/email.verify", body={"email": email, "route": "bounceban"})
        items = (data or {}).get("items")
        if isinstance(items, list) and items:
            data = items[0]
        return str((data or {}).get("status") or "").lower() == "good"

    def find(self, name: str, linkedin_url: str, domain: str = "") -> Optional[str]:
        """First address that BounceBan calls "good", or None."""
        steps = (lambda: self.reverse_contact(name, linkedin_url, domain),
                 lambda: self.hunter(name, domain))
        for step in steps:  # lazy: Hunter is only asked when Reverse Contact gave nothing good
            candidate = step()
            if candidate and self.bounceban_good(candidate):
                return candidate
        return None

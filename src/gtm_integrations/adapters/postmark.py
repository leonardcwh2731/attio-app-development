"""Postmark adapter: send the failed-job alert email to the operator."""

from __future__ import annotations

import os
from typing import Optional

from ._http import Opener, send

SEND_URL = "https://api.postmarkapp.com/email"


class PostmarkAlerter:
    """Real :class:`~gtm_integrations.attio_sync.providers.Alerter`."""

    def __init__(self, opener: Optional[Opener] = None) -> None:
        self.token = os.environ["POSTMARK_SERVER_TOKEN"]
        self.sender = os.environ["POSTMARK_FROM_EMAIL"]
        self.to = os.environ["ALERT_EMAIL_TO"]
        self.opener = opener

    def alert(self, subject: str, body: str) -> None:
        send("POST", SEND_URL, opener=self.opener,
             headers={"X-Postmark-Server-Token": self.token},
             json_body={"From": self.sender, "To": self.to, "Subject": subject,
                        "TextBody": body, "MessageStream": "outbound"})

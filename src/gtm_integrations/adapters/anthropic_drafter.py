"""Anthropic (Claude) adapter for the compose-outreach draft."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

from ..attio_sync.providers import Draft
from ._http import Opener, send

MESSAGES_URL = "https://api.anthropic.com/v1/messages"

# example prompt, simplified
DRAFT_PROMPT = (
    "Write a short, warm reconnection email (under 80 words) from {sender} to {name}. "
    "Use only these facts: {facts}. Return JSON with keys subject and body."
)


class AnthropicDrafter:
    """Real :class:`~gtm_integrations.attio_sync.providers.Drafter`."""

    def __init__(self, model: str = "claude-sonnet-4-6", opener: Optional[Opener] = None) -> None:
        self.key = os.environ["ANTHROPIC_API_KEY"]
        self.model = model
        self.opener = opener

    def draft(self, contact: Dict[str, Any], sender_name: str) -> Draft:
        prompt = DRAFT_PROMPT.format(sender=sender_name, name=contact.get("full_name"),
                                     facts=contact.get("narrative") or "none")
        res = send("POST", MESSAGES_URL, opener=self.opener, timeout=30,
                   headers={"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                   json_body={"model": self.model, "max_tokens": 400,
                              "messages": [{"role": "user", "content": prompt}]})
        text = res["json"]["content"][0]["text"]
        data = json.loads(text[text.find("{"): text.rfind("}") + 1])
        return Draft(subject=data["subject"], body=data["body"])

"""Small interfaces for the outside services the sync and actions use.

Each has a mock that returns fixture data, so nothing here needs a key to run.
"""

from __future__ import annotations

import json
import os
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Protocol


class Alerter(Protocol):
    """Where a failed job is reported. Production sent an email to the operator."""

    def alert(self, subject: str, body: str) -> None: ...


class MemoryAlerter:
    """Keeps alerts in a list (tests, demo)."""

    def __init__(self) -> None:
        self.sent: List[Dict[str, str]] = []

    def alert(self, subject: str, body: str) -> None:
        self.sent.append({"subject": subject, "body": body})


class Extractor(Protocol):
    """Reads a contact's history and proposes AI-classified fields."""

    def extract(self, person: Dict[str, Any]) -> Dict[str, Any]: ...


class MockExtractor:
    """Returns fixed AI guesses, so lock behaviour is easy to see."""

    def __init__(self, guesses: Optional[Dict[str, Dict[str, Any]]] = None) -> None:
        self.guesses = guesses or {}

    def extract(self, person: Dict[str, Any]) -> Dict[str, Any]:
        default = {"relationship_type": "prospect", "source": "inbound",
                   "narrative": f"Exchanged emails with {person.get('name', 'this contact')}."}
        return {**default, **self.guesses.get(person["record_id"], {})}


class EmailFinder(Protocol):
    """Finds a current, verified work email for a person."""

    def find(self, name: str, linkedin_url: str) -> Optional[str]: ...


class MockEmailFinder:
    """Looks emails up in a fixture map keyed by LinkedIn URL."""

    def __init__(self, known: Dict[str, str]) -> None:
        self.known = known

    def find(self, name: str, linkedin_url: str) -> Optional[str]:
        return self.known.get(linkedin_url)


@dataclass
class Draft:
    subject: str
    body: str


class Drafter(Protocol):
    """Writes a short reconnection email from what we know about a contact."""

    def draft(self, contact: Dict[str, Any], sender_name: str) -> Draft: ...


class TemplateDrafter:
    """Deterministic drafter used by default. No model call."""

    def draft(self, contact: Dict[str, Any], sender_name: str) -> Draft:
        first = (contact.get("full_name") or "there").split()[0]
        history = contact.get("narrative") or "we last spoke"
        return Draft(
            subject=f"Catching up, {first}",
            body=(f"Hi {first},\n\n{history} It has been a while, and I would like to hear "
                  f"what you are working on now.\n\nFree for a short call next week?\n\n"
                  f"{sender_name}"),
        )


# example prompt, simplified
DRAFT_PROMPT = (
    "Write a short, warm reconnection email (under 80 words) from {sender} to {name}. "
    "Use only these facts: {facts}. Return JSON with keys subject and body."
)


class AnthropicDrafter:
    """Optional real drafter. Used only when ANTHROPIC_API_KEY is set."""

    def __init__(self, model: str = "claude-sonnet-4-6") -> None:
        self.key = os.environ["ANTHROPIC_API_KEY"]
        self.model = model

    def draft(self, contact: Dict[str, Any], sender_name: str) -> Draft:
        prompt = DRAFT_PROMPT.format(sender=sender_name, name=contact.get("full_name"),
                                     facts=contact.get("narrative") or "none")
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=json.dumps({"model": self.model, "max_tokens": 400,
                             "messages": [{"role": "user", "content": prompt}]}).encode(),
            headers={"x-api-key": self.key, "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - fixed host
            text = json.loads(resp.read())["content"][0]["text"]
        data = json.loads(text[text.find("{"): text.rfind("}") + 1])
        return Draft(subject=data["subject"], body=data["body"])


def default_drafter() -> Drafter:
    """Pick the real drafter when a key is present, else the template one."""
    return AnthropicDrafter() if os.environ.get("ANTHROPIC_API_KEY") else TemplateDrafter()

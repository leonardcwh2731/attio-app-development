"""Small interfaces for the outside services the sync and actions use.

Each has a mock that returns fixture data, so nothing here needs a key to run.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Protocol


class Alerter(Protocol):
    """Where a failed job is reported. Production emails the operator via Postmark."""

    def alert(self, subject: str, body: str) -> None: ...


class MemoryAlerter:
    """Mock of the Postmark alerter: keeps alerts in a list (tests, demo)."""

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
    """Finds a current, verified work email for a person.

    Production runs the shared email waterfall (Reverse Contact, then Hunter, every address
    checked by BounceBan, all through the Monid gateway). See ``adapters/monid_waterfall.py``.
    """

    def find(self, name: str, linkedin_url: str, domain: str = "") -> Optional[str]: ...


class MockEmailFinder:
    """Mock of the email waterfall: looks emails up in a fixture map keyed by LinkedIn URL."""

    def __init__(self, known: Dict[str, str]) -> None:
        self.known = known

    def find(self, name: str, linkedin_url: str, domain: str = "") -> Optional[str]:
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


def default_drafter() -> Drafter:
    """Claude (via the Anthropic adapter) when ANTHROPIC_API_KEY is set, else the template."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        from .adapters.anthropic_drafter import AnthropicDrafter

        return AnthropicDrafter()
    return TemplateDrafter()

"""Helpers that turn the synthetic fixtures into a ready-to-use environment."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

from .attio_sync.crm import MockAttioClient, TokenGrant
from .attio_sync.providers import MockProspeoFinder
from .attio_sync.store import Store

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "data" / "sample"


class FakeClock:
    """A clock the demo and tests can move forward by hand."""

    def __init__(self, start: float = 1_780_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class SampleEnv:
    store: Store
    crm: MockAttioClient
    finder: MockProspeoFinder
    clock: FakeClock
    tenants: List[Dict[str, Any]] = field(default_factory=list)
    people: List[Dict[str, Any]] = field(default_factory=list)


def load_crm_env(path: Path = SAMPLE_DIR / "crm_fixture.json",
                 clock: Any = None) -> SampleEnv:
    """Create tenant shells, a mock CRM holding the fixture people, and install codes.

    Tenants are NOT connected yet: run the OAuth flow to bind them.
    """
    data = json.loads(Path(path).read_text())
    clock = clock or FakeClock()
    store = Store(clock=clock if callable(clock) else time.time)
    crm = MockAttioClient()
    for tenant in data["tenants"]:
        store.add_tenant(tenant["tenant_id"], tenant["display_name"])
        crm.add_install(f"code-{tenant['tenant_id']}",
                        TokenGrant(tenant["access_token"], tenant["workspace_id"], ["read"]))
    first_token = data["tenants"][0]["access_token"]
    for person in data["people"]:
        crm.put_person(first_token, person)
    return SampleEnv(store, crm, MockProspeoFinder(data["email_finder"]), clock,
                     data["tenants"], data["people"])

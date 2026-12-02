from __future__ import annotations

import json

import pytest

from gtm_integrations.attio_sync import oauth, webhook, worker
from gtm_integrations.attio_sync.crm import MockAttioClient, TokenGrant
from gtm_integrations.attio_sync.providers import MemoryAlerter, MockExtractor
from gtm_integrations.attio_sync.store import Store
from gtm_integrations.sample import FakeClock

WS = "ws-test"
SECRET = "test-signing-secret"
TOKEN = "test-access-token"


def person(rid: str, **extra):
    base = {"object": "people", "record_id": rid, "name": "Pat Example",
            "emails": [f"{rid}@example.com"], "linkedin": f"https://www.linkedin.com/in/{rid}-x",
            "relationship_type": None, "source": None, "do_not_contact": False}
    base.update(extra)
    return base


def signed(events, secret=SECRET):
    body = json.dumps({"events": events}).encode()
    return body, {"Attio-Signature": webhook.sign(secret, body)}


def evt(kind, rid, ws=WS, **extra):
    raw = {"event_type": kind, "id": {"workspace_id": ws, "object_id": "o", "record_id": rid}}
    raw.update(extra)
    return raw


class Env:
    def __init__(self):
        self.clock = FakeClock()
        self.store = Store(clock=self.clock)
        self.crm = MockAttioClient()
        self.cipher = oauth.DemoCipher()
        self.alerter = MemoryAlerter()
        self.store.add_tenant("t1", "Tenant One")
        self.store.bind_workspace("t1", WS, self.cipher.encrypt(TOKEN), SECRET)
        self.crm.add_install("unused", TokenGrant(TOKEN, WS))
        self.deps = worker.WorkerDeps(self.store, self.crm, self.cipher, MockExtractor(),
                                      self.alerter)

    def deliver(self, *events):
        body, headers = signed(list(events))
        return webhook.receive_webhook(self.store, body, headers)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Real adapters must never reach the network in tests."""
    import urllib.request

    def _blocked(*_a, **_k):
        raise AssertionError("network call attempted in a test")

    monkeypatch.setattr(urllib.request, "urlopen", _blocked)


@pytest.fixture
def env():
    return Env()

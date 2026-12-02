"""Real adapters are checked for request shape with a fake opener. No network."""

from __future__ import annotations

import io
import json

from gtm_integrations.adapters import attio, prospeo
from gtm_integrations.readonly_mcp.security import AccessTokens
from gtm_integrations.readonly_mcp.signin import MockGoogleSignIn, SignInFlow


class FakeOpener:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        status, body = self.replies.pop(0)
        resp = io.BytesIO(json.dumps(body).encode())
        resp.status = status
        return resp


def test_attio_patch_uses_v2_envelope_and_attribute_slugs():
    opener = FakeOpener((200, {}))
    attio.AttioClient("cid", "sec", "https://api.example.com/cb", opener=opener).patch_person(
        "tok", "rec-1", {"emails": ["a@example.com"], "tracking": True})
    req = opener.requests[0]
    assert req.get_method() == "PATCH"
    assert req.full_url == "https://api.attio.com/v2/objects/people/records/rec-1"
    assert req.headers["Authorization"] == "Bearer tok"
    assert json.loads(req.data) == {"data": {"values": {
        "email_addresses": [{"email_address": "a@example.com"}],
        "tracking_in_progress": "True"}}}


def test_attio_fetch_flattens_values_and_404_means_not_a_person():
    record = {"id": {"record_id": "rec-1"}, "values": {
        "name": [{"full_name": "Pat Example"}],
        "email_addresses": [{"email_address": "pat@example.com"}],
        "linkedin": [{"value": "https://www.linkedin.com/in/pat-x"}],
        "relationship_type": [{"option": {"title": "client"}}]}}
    client = attio.AttioClient("c", "s", "r", opener=FakeOpener((200, {"data": record}),
                                                                 (404, {})))
    person = client.fetch_person("tok", "rec-1")
    assert person["name"] == "Pat Example" and person["emails"] == ["pat@example.com"]
    assert person["relationship_type"] == ["client"]
    assert client.fetch_person("tok", "rec-2") is None


def test_prospeo_accepts_only_verified_unmasked_emails():
    def finder(body):
        return prospeo.ProspeoEmailFinder("key", opener=FakeOpener((200, body)))

    good = {"person": {"email": {"email": "pat@example.com", "status": "VERIFIED",
                                 "revealed": True}}}
    masked = {"person": {"email": {"email": "p***@example.com", "status": "VERIFIED",
                                   "revealed": False}}}
    assert finder(good).find("Pat", "u") == "pat@example.com"
    assert finder(masked).find("Pat", "u") is None
    assert finder({"error": True, "error_code": "NO_MATCH"}).find("Pat", "u") is None
    opener = FakeOpener((200, good))
    prospeo.ProspeoEmailFinder("key", opener=opener).find("Pat", "https://x")
    sent = json.loads(opener.requests[0].data)
    assert sent["only_verified_email"] is True and opener.requests[0].headers["X-key"] == "key"


def test_google_sign_in_issues_tokens_only_to_verified_allowlisted_emails():
    tokens = AccessTokens(["operator@example.com"])
    flow = SignInFlow(MockGoogleSignIn({"ok": "Operator@example.com",
                                        "outsider": "x@example.com"}), tokens)
    for code, expected in (("ok", True), ("outsider", False), ("unknown", False)):
        state = flow.start().split("state=")[1]
        assert (flow.finish(code, state) is not None) is expected
        assert flow.finish(code, state) is None  # state is single-use

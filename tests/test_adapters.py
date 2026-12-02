"""Real adapters are checked for request shape with a fake opener. No network."""

from __future__ import annotations

import io
import json

from attio_app.adapters import attio, monid_waterfall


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


def _run(data, http=200, status="COMPLETED"):
    return {"status": status, "providerResponse": {"httpStatus": http}, "output": {"data": data}}


def _waterfall(*replies):
    opener = FakeOpener(*[(200, r) for r in replies])
    return monid_waterfall.MonidEmailWaterfall("key", opener=opener, sleep=lambda _s: None), opener


def test_waterfall_takes_reverse_contact_when_bounceban_says_good():
    rc = _run({"result": [{"type": "personal", "value": "pat@home.example.com"},
                          {"type": "professional", "value": "Pat@Acme.example.com"}]})
    finder, opener = _waterfall(rc, _run({"status": "good"}))
    assert finder.find("Pat Example", "https://x", "acme.example.com") == "pat@acme.example.com"
    first = json.loads(opener.requests[0].data)
    assert first["provider"] == "reversecontact" and first["input"]["body"]["url"] == "https://x"
    assert json.loads(opener.requests[1].data)["input"]["body"]["route"] == "bounceban"
    assert opener.requests[0].headers["Authorization"] == "Bearer key"


def test_waterfall_falls_through_to_hunter_when_first_address_is_risky():
    finder, opener = _waterfall(
        _run({"result": [{"type": "professional", "value": "p@acme.example.com"}]}),
        _run({"status": "risky"}),
        _run({"email": "pat.example@acme.example.com"}),
        _run({"items": [{"email": "pat.example@acme.example.com", "status": "good"}]}))
    assert finder.find("Pat Example", "u", "acme.example.com") == "pat.example@acme.example.com"
    hunter = json.loads(opener.requests[2].data)
    assert hunter["provider"] == "hunterio"
    assert hunter["input"]["queryParams"]["domain"] == "acme.example.com"


def test_waterfall_miss_no_domain_and_polling():
    # Reverse Contact misses (provider 404 inside a finished run); no domain, so no Hunter.
    finder, opener = _waterfall(_run({}, http=404))
    assert finder.find("Pat Example", "u") is None and len(opener.requests) == 1
    # A slow provider returns a run id first; the adapter polls until it finishes.
    finder, opener = _waterfall({"runId": "r1", "status": "RUNNING"},
                                _run({"result": [{"type": "professional",
                                                  "value": "p@acme.example.com"}]}),
                                _run({"status": "bad"}), _run({}, http=404))
    assert finder.find("Pat Example", "u", "acme.example.com") is None
    assert opener.requests[1].full_url.endswith("/v1/runs/r1")

from __future__ import annotations

import json

import pytest

from gtm_integrations.readonly_mcp import tools
from gtm_integrations.readonly_mcp.dataset import Dataset, _freeze, load
from gtm_integrations.readonly_mcp.security import REDACTED, AccessTokens, AuditLog, scrub
from gtm_integrations.readonly_mcp.server import McpServer
from gtm_integrations.sample import FakeClock

ALLOWED = "operator@example.com"


@pytest.fixture
def setup():
    clock = FakeClock()
    tokens = AccessTokens([ALLOWED], ttl_s=60, clock=clock)
    audit = AuditLog()
    return McpServer(load(), tokens, audit), tokens, audit, clock


def rpc(server, token, method, params=None, mid=1):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if mid is not None:
        msg["id"] = mid
    return server.handle_http(headers, json.dumps(msg).encode())


def test_sign_in_rules(setup):
    server, tokens, _, clock = setup
    assert rpc(server, None, "ping")[0] == 401
    assert rpc(server, "made-up", "ping")[0] == 401
    assert rpc(server, tokens.issue("not-listed@example.com"), "ping")[0] == 401
    good = tokens.issue(ALLOWED)
    assert rpc(server, good, "ping")[0] == 200
    clock.advance(61)
    assert rpc(server, good, "ping")[0] == 401
    fresh = tokens.issue(ALLOWED)
    tokens.revoke_all()
    assert rpc(server, fresh, "ping")[0] == 401


def test_initialize_and_tools_list(setup):
    server, tokens, _, _ = setup
    tok = tokens.issue(ALLOWED)
    res = rpc(server, tok, "initialize", {"protocolVersion": "1999-01-01"})[2]["result"]
    assert res["protocolVersion"] == "2025-06-18"
    listed = rpc(server, tok, "tools/list")[2]["result"]["tools"]
    assert {t["name"] for t in listed} == {"list_clients", "get_contact", "outcome_metrics"}
    assert all(t["annotations"]["readOnlyHint"] for t in listed)


def test_notifications_batches_and_unknown_methods(setup):
    server, tokens, _, _ = setup
    tok = tokens.issue(ALLOWED)
    assert rpc(server, tok, "notifications/initialized", mid=None)[0] == 202
    assert rpc(server, tok, "resources/write")[2]["error"]["code"] == -32601
    batch = [{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in (1, 2)]
    status, _, body = server.handle_http({"Authorization": f"Bearer {tok}"},
                                         json.dumps(batch).encode())
    assert status == 200 and [r["id"] for r in body] == [1, 2]


def test_row_cap_holds_even_when_more_is_asked_for():
    clients = _freeze([{"client_id": "c1", "name": "Big Client"}])
    contacts = _freeze([{"client_id": "c1", "full_name": f"Person {i}",
                         "work_email": f"p{i}@example.com"} for i in range(500)])
    out = tools.get_contact(Dataset(clients, contacts),
                            {"client": "c1", "query": "person", "limit": 10_000})
    assert len(out["contacts"]) == tools.MAX_ROWS == 200 and out["truncated"]


def test_secrets_are_scrubbed_from_replies(setup):
    fake_key = "sk" + "-fake-" + "0" * 14  # built at runtime so scanners do not flag it
    nested = {"rows": [{"name": "x", "access_token": "abc", "note": f"key {fake_key}"}],
              "dashboard_token": "d"}
    clean = scrub(nested)
    assert "dashboard_token" not in clean and "access_token" not in clean["rows"][0]
    assert clean["rows"][0]["note"] == f"key {REDACTED}"
    server, tokens, _, _ = setup
    text = rpc(server, tokens.issue(ALLOWED), "tools/call",
               {"name": "list_clients", "arguments": {}})[2]["result"]["content"][0]["text"]
    assert "dashboard_token" not in text and "dtok-" not in text


def test_every_call_is_audited_including_failures(setup):
    server, tokens, audit, _ = setup
    tok = tokens.issue(ALLOWED)
    rpc(server, tok, "tools/call", {"name": "outcome_metrics",
                                    "arguments": {"client": "client-1"}})
    rpc(server, tok, "tools/call", {"name": "outcome_metrics",
                                    "arguments": {"client": "nobody"}})
    rpc(server, tok, "tools/call", {"name": "get_contact",
                                    "arguments": {"client": "client-1", "query": "x",
                                                  "note": "Bearer abcdefghijklmnop"}})
    rows = audit.entries()
    assert [(r["tool"], r["ok"]) for r in rows] == [
        ("outcome_metrics", 1), ("outcome_metrics", 0), ("get_contact", 0)]
    assert all(r["email"] == ALLOWED for r in rows)
    assert "abcdefghijklmnop" not in rows[2]["arguments"]


def test_outcome_metrics_are_cumulative(setup):
    server, tokens, _, _ = setup
    res = server.call_tool(ALLOWED, "outcome_metrics", {"client": "Demo Agency B"})
    m = json.loads(res["content"][0]["text"])
    assert m["suggested"] >= m["reached_out"] >= m["replied"] >= m["meetings"]

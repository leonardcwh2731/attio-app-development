"""End-to-end demo on synthetic fixtures. No keys, no network.

Part 1 walks a CRM install, a stream of signed webhooks, the worker, an operator-pin
lock, a failed job, and the two in-CRM operator actions.
Part 2 talks to the read-only MCP server the way an AI assistant would.
"""

from __future__ import annotations

import json
from typing import Any, Dict

from gtm_integrations.attio_sync import actions, oauth, sync, webhook, worker
from gtm_integrations.attio_sync.providers import MemoryAlerter, MockExtractor, TemplateDrafter
from gtm_integrations.readonly_mcp import dataset
from gtm_integrations.readonly_mcp.security import AccessTokens, AuditLog
from gtm_integrations.readonly_mcp.server import McpServer
from gtm_integrations.readonly_mcp.signin import MockGoogleSignIn, SignInFlow
from gtm_integrations.sample import load_crm_env

WS_A, WS_B = "ws-0001", "ws-0002"


def heading(text: str) -> None:
    print(f"\n=== {text} " + "=" * max(0, 70 - len(text)))


def event(kind: str, record_id: str, ws: str = WS_A, **extra: Any) -> Dict[str, Any]:
    raw = {"event_type": kind, "id": {"workspace_id": ws, "object_id": "obj-people",
                                      "record_id": record_id}}
    raw.update(extra)
    return raw


def deliver(env, secret: str, events: list, label: str, *, tamper: bool = False) -> None:
    body = json.dumps({"webhook_id": "wh-demo", "events": events}).encode()
    sig = webhook.sign(secret, body)
    if tamper:
        body = body.replace(b"record.", b"record. ")
    status, reply = webhook.receive_webhook(env.store, body, {"Attio-Signature": sig})
    detail = {k: v for k, v in reply.items() if k != "ok"}
    print(f"  {label:<44} -> {status} {detail}")


def show_jobs(results: list) -> None:
    for r in results:
        print(f"  job {r['job']:>2}  {r['event']:<15} {r['status']:<9} {r['note']}")


def part_one() -> None:
    env = load_crm_env()
    cipher = oauth.default_cipher()
    alerter = MemoryAlerter()
    extractor = MockExtractor({"rec-001": {"relationship_type": "prospect",
                                           "narrative": "Worked on a spring launch film."}})
    deps = worker.WorkerDeps(env.store, env.crm, cipher, extractor, alerter)
    secret_a = env.tenants[0]["webhook_secret"]

    heading("1. Install the Attio app (OAuth)")
    cfg = oauth.InstallConfig("https://crm.example.com/oauth/authorize", "demo-client-id",
                              "https://api.example.com/oauth/callback")
    keys = {}
    for t in env.tenants:
        link = oauth.start_install(env.store, t["tenant_id"], cfg)
        state = link.split("state=")[1]
        bound = oauth.handle_callback(env.store, env.crm, cipher,
                                      code=f"code-{t['tenant_id']}", state=state)
        env.store.set_webhook_secret(bound, t["webhook_secret"])
        keys[bound], key_hash = actions.issue_api_key()
        env.store.set_api_key_hash(bound, key_hash)
        stored = env.store.tenant(bound).encrypted_access_token
        print(f"  {t['display_name']:<14} bound to {t['workspace_id']}; "
              f"token stored {type(cipher).__name__}-encrypted as {stored[:12]}...")
    try:
        oauth.handle_callback(env.store, env.crm, cipher, code="code-x", state=state)
    except oauth.OAuthError as exc:
        print(f"  replaying a used state nonce                -> refused ({exc.code})")

    heading("2. Native Attio webhooks arrive (verify, resolve tenant, enqueue)")
    created_1 = event("record.created", "rec-001")
    deliver(env, secret_a, [created_1], "record.created rec-001")
    deliver(env, secret_a, [created_1], "same delivery retried by the CRM")
    deliver(env, secret_a, [event("record.created", "rec-002"),
                            event("record.created", "rec-003")], "batch: rec-002 + rec-003")
    deliver(env, secret_a, [event("record.created", "rec-co-1")], "record.created (a company)")
    deliver(env, secret_a, [event("record.created", "rec-004")], "body altered after signing",
            tamper=True)
    deliver(env, secret_a, [event("record.created", "rec-9", ws="ws-unknown")],
            "unknown workspace")
    env.crm.fail_patches.add("rec-006")
    deliver(env, secret_a, [event("record.created", "rec-006")], "record.created rec-006")
    print(f"  queue now: {env.store.job_counts()}")

    heading("3. Worker drains the queue")
    show_jobs(worker.drain(deps))

    heading("4. Our own write-back fires an update webhook (echo)")
    deliver(env, secret_a, [event("record.updated", "rec-001")], "record.updated rec-001")
    show_jobs(worker.drain(deps))

    heading("5. Operator corrects a field in the CRM -> lock")
    env.clock.advance(300)
    token_a = env.tenants[0]["access_token"]
    env.crm.records[token_a]["rec-001"]["relationship_type"] = ["client"]
    deliver(env, secret_a, [event("record.updated", "rec-001")], "operator sets type = client")
    show_jobs(worker.drain(deps))
    skipped = sync.apply_extraction(env.store, "tenant-a", "rec-001",
                                    {"relationship_type": "prospect", "narrative": "Refreshed."})
    row = env.store.contact("tenant-a", "rec-001")
    print(f"  nightly AI extraction skipped {skipped}; stored type stays "
          f"'{row['relationship_type']}' (locked={row['relationship_type_locked']})")

    heading("6. Delete and merge in the CRM -> soft delete")
    deliver(env, secret_a, [event("record.deleted", "rec-002"),
                            event("record.merged", "rec-003", merged_into_record_id="rec-001")],
            "rec-002 deleted, rec-003 merged into 001")
    show_jobs(worker.drain(deps))

    heading("7. Failed jobs are alerted, never auto-retried")
    print(f"  queue: {env.store.job_counts()}")
    for a in alerter.sent:
        print(f"  ALERT: {a['subject']}")

    heading("8. Attio App SDK actions (operator buttons inside Attio)")
    auth_a = {"Authorization": f"Bearer {keys['tenant-a']}"}
    body = {"workspaceId": WS_A, "recordId": "rec-001", "object": "people"}
    print("  enrich email (tenant A key)   ->",
          *actions.enrich_email(env.store, env.crm, cipher, env.finder, auth_a, body))
    print("  enrich email (wrong key)      ->",
          *actions.enrich_email(env.store, env.crm, cipher, env.finder,
                                {"Authorization": "Bearer nope"}, body))
    print("  enrich email (B key, A's ws)  ->",
          *actions.enrich_email(env.store, env.crm, cipher, env.finder,
                                {"Authorization": f"Bearer {keys['tenant-b']}"}, body))
    status, reply = actions.compose_outreach(env.store, TemplateDrafter(), auth_a, body,
                                             sender_name="Alex at Demo Agency A")
    data = reply["data"]
    print(f"  compose outreach              -> {status} to={data['to']}")
    print(f"    subject: {data['subject']}")
    print(f"    url:     {data['url'][:78]}...")

    heading("Relationship database after the run (tenant A)")
    print(f"  {'record':<8} {'name':<22} {'type':<10} {'locked':<7} {'tracked':<8} deleted")
    for rid in ("rec-001", "rec-002", "rec-003", "rec-006"):
        c = env.store.contact("tenant-a", rid) or {}
        print(f"  {rid:<8} {str(c.get('full_name')):<22} {str(c.get('relationship_type')):<10}"
              f" {c.get('relationship_type_locked', '-')!s:<7} {c.get('tracked', '-')!s:<8}"
              f" {'yes' if c.get('deleted_in_crm_at') else 'no'}")


def part_two() -> None:
    heading("9. Read-only MCP server (what Claude sees as a custom connector)")
    tokens = AccessTokens(allowlist=["operator@example.com"])
    audit = AuditLog()
    server = McpServer(dataset.load(), tokens, audit)

    def rpc(token: Any, method: str, params: Dict[str, Any] = None, mid: int = 1):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        body = json.dumps({"jsonrpc": "2.0", "id": mid, "method": method,
                           "params": params or {}}).encode()
        return server.handle_http(headers, body)

    signin = SignInFlow(MockGoogleSignIn({"code-op": "operator@example.com",
                                          "code-other": "someone@example.com"}), tokens)
    print(f"  no token                       -> {rpc(None, 'tools/list')[0]}")
    state = signin.start().split("state=")[1]
    print(f"  Google sign-in, not allowlisted -> token issued: "
          f"{signin.finish('code-other', state) is not None}")
    state = signin.start().split("state=")[1]
    tok = signin.finish("code-op", state)
    print(f"  Google sign-in, allowlisted    -> token issued: {tok is not None}")
    init = rpc(tok, "initialize", {"protocolVersion": "2025-06-18"})[2]["result"]
    print(f"  initialize                     -> {init['serverInfo']['name']} "
          f"protocol {init['protocolVersion']}")
    names = [t["name"] for t in rpc(tok, "tools/list")[2]["result"]["tools"]]
    print(f"  tools/list                     -> {names}")

    def call(name: str, args: Dict[str, Any]) -> Any:
        res = rpc(tok, "tools/call", {"name": name, "arguments": args})[2]["result"]
        return res["isError"], res["content"][0]["text"]

    _, text = call("list_clients", {})
    first = json.loads(text)["clients"][0]
    print(f"  list_clients (first row)       -> {first}")
    print("    note: dashboard_token was scrubbed from the reply")
    _, text = call("outcome_metrics", {"client": "Demo Agency A"})
    print(f"  outcome_metrics(Demo Agency A) -> {json.loads(text)}")
    _, text = call("get_contact", {"client": "client-3", "query": "an", "limit": 5000})
    got = json.loads(text)
    print(f"  get_contact(query='an', limit=5000) -> {len(got['contacts'])} rows, "
          f"limit clamped to 200; first: {got['contacts'][0]['full_name']}")
    err, text = call("delete_contact", {"id": 1})
    print(f"  delete_contact                 -> isError={err}: {text}")

    print("\n  audit log:")
    for row in audit.entries():
        print(f"    {row['email']:<22} {row['tool']:<16} ok={row['ok']} rows={row['rows']} "
              f"args={row['arguments']}")


if __name__ == "__main__":
    part_one()
    part_two()

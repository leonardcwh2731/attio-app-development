from __future__ import annotations

import json

from conftest import SECRET, WS, evt, signed

from gtm_integrations.attio_sync import webhook


def test_signature_is_checked_over_the_exact_raw_bytes():
    body = b'{"a": 1}'
    sig = webhook.sign(SECRET, body)
    assert webhook.verify_signature(sig, SECRET, body)
    assert not webhook.verify_signature(sig, SECRET, b'{"a":1}')  # same JSON, other bytes
    assert not webhook.verify_signature(sig, "", body)
    assert not webhook.verify_signature(None, SECRET, body)


def test_created_key_is_stable_and_update_key_is_per_delivery():
    e = {"event_type": "record.created", "workspace_id": WS, "object_id": "o", "record_id": "r"}
    assert webhook.derive_event_key(e) == webhook.derive_event_key(dict(e))
    u = dict(e, event_type="record.updated")
    assert webhook.derive_event_key(u) != webhook.derive_event_key(u)


def test_retry_of_same_created_delivery_is_skipped(env):
    first = env.deliver(evt("record.created", "r1"))
    second = env.deliver(evt("record.created", "r1"))
    assert first == (200, {"ok": True, "queued": 1, "skipped_duplicate": 0, "rejected": 0})
    assert second[1]["skipped_duplicate"] == 1
    assert env.store.job_counts() == {"queued": 1}


def test_two_real_edits_with_identical_bodies_both_enqueue(env):
    env.deliver(evt("record.updated", "r1"))
    env.deliver(evt("record.updated", "r1"))
    assert env.store.job_counts() == {"queued": 2}


def test_tampered_body_is_rejected_and_nothing_enqueued(env):
    body, headers = signed([evt("record.created", "r1")])
    status, reply = webhook.receive_webhook(env.store, body.replace(b"r1", b"r2"), headers)
    assert status == 401 and reply == {"error": "bad_signature"}
    assert env.store.job_counts() == {}


def test_legacy_header_name_and_case_are_accepted(env):
    body, headers = signed([evt("record.created", "r1")])
    status, _ = webhook.receive_webhook(env.store, body,
                                        {"x-attio-SIGNATURE": headers["Attio-Signature"]})
    assert status == 200


def test_unknown_workspace_is_counted_not_named(env):
    status, reply = env.deliver(evt("record.created", "r1", ws="ws-other"))
    assert status == 200 and reply["rejected"] == 1
    assert "ws-other" not in json.dumps(reply)


def test_tenant_on_another_crm_is_rejected(env):
    env.store.add_tenant("t2", "Other", crm_system="pipedrive")
    env.store.bind_workspace("t2", "ws-2", "x", SECRET)
    assert env.deliver(evt("record.created", "r1", ws="ws-2"))[1]["rejected"] == 1


def test_bad_json_and_empty_payloads_get_400(env):
    assert webhook.receive_webhook(env.store, b"not json", {})[0] == 400
    body, headers = signed([{"event_type": "record.created", "id": {"workspace_id": WS}}])
    assert webhook.receive_webhook(env.store, body, headers)[0] == 400

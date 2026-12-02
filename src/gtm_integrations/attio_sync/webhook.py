"""Inbound webhook receiver: verify, resolve tenant, enqueue, return fast.

Nothing slow happens here. The CRM retries any delivery that does not get a quick 2xx,
so all real work (fetching the record, enrichment, writing back) is left to the worker.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from .store import Store

SIGNATURE_HEADERS = ("attio-signature", "x-attio-signature")

Response = Tuple[int, Dict[str, Any]]


def sign(secret: str, raw_body: bytes) -> str:
    """Hex HMAC-SHA256 of the raw request body. The CRM signs deliveries the same way."""
    return hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()


def verify_signature(header_value: Optional[str], secret: Optional[str],
                     raw_body: bytes) -> bool:
    """Constant-time check of a signature header against the raw body.

    The signature must be computed over the exact bytes received. Re-serialising parsed
    JSON changes whitespace and key order and breaks the match.
    """
    if not header_value or not secret:
        return False
    return hmac.compare_digest(header_value.strip(), sign(secret, raw_body))


def derive_event_key(event: Dict[str, Any],
                     nonce: Callable[[], str] = lambda: uuid.uuid4().hex) -> str:
    """Build the idempotency key for one event.

    Native deliveries carry no event id. For ``record.created`` the identity
    ``workspace|object|record|event_type`` happens once per record, so its hash makes
    retries collapse onto the same row. For updates the body is the same whatever value
    changed, so hashing it would silently drop a second real edit; those get a
    per-delivery nonce and the handlers are written to be idempotent instead.
    """
    parts = [event["workspace_id"], event.get("object_id") or "", event["record_id"],
             event["event_type"]]
    if event["event_type"] != "record.created":
        parts.append(nonce())
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def normalise_events(body: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flatten a delivery (``{"events": [...]}`` or one bare event) into worker events."""
    raw_events = body.get("events")
    if raw_events is None and body.get("event_type"):
        raw_events = [body]
    out: List[Dict[str, Any]] = []
    for raw in raw_events or []:
        ids = raw.get("id")
        if not raw.get("event_type") or not isinstance(ids, dict):
            continue
        record_id = ids.get("record_id") or raw.get("parent_record_id")
        if not ids.get("workspace_id") or not record_id:
            continue
        out.append({
            "event_type": raw["event_type"],
            "workspace_id": ids["workspace_id"],
            "object_id": ids.get("object_id"),
            "record_id": record_id,
            "merged_into": raw.get("merged_into_record_id"),
        })
    return out


def _header(headers: Mapping[str, str], names: Tuple[str, ...]) -> Optional[str]:
    lowered = {k.lower(): v for k, v in headers.items()}
    for name in names:
        if lowered.get(name):
            return lowered[name]
    return None


def receive_webhook(store: Store, raw_body: bytes, headers: Mapping[str, str],
                    nonce: Callable[[], str] = lambda: uuid.uuid4().hex) -> Response:
    """Handle one POST. Returns ``(status, json_body)``.

    Unknown workspaces are counted, not reported by id, so the endpoint never confirms
    which workspaces exist. A bad signature fails the whole delivery with 401.
    """
    try:
        body = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError):
        return 400, {"error": "invalid_json"}
    if not isinstance(body, dict):
        return 400, {"error": "invalid_json"}
    events = normalise_events(body)
    if not events:
        return 400, {"error": "no_events"}

    signature = _header(headers, SIGNATURE_HEADERS)
    queued = duplicate = rejected = 0
    for event in events:
        tenant = store.tenant_by_workspace(event["workspace_id"])
        if tenant is None or tenant.crm_system != "attio":
            rejected += 1
            continue
        if not verify_signature(signature, tenant.webhook_secret, raw_body):
            return 401, {"error": "bad_signature"}
        added = store.enqueue(
            workspace_id=event["workspace_id"], event_key=derive_event_key(event, nonce),
            tenant_id=tenant.tenant_id, event_type=event["event_type"], payload=event,
        )
        if added:
            queued += 1
        else:
            duplicate += 1
    return 200, {"ok": True, "queued": queued, "skipped_duplicate": duplicate,
                 "rejected": rejected}

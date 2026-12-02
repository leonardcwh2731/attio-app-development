"""Operator actions triggered from a button inside the CRM.

Both actions authenticate with a per-tenant bearer key (stored only as a SHA-256 hash),
and both check that the workspace in the request belongs to that key's tenant.

* **enrich email** - find a current verified email and write it back to the CRM.
* **compose outreach** - draft a reconnection email and return a ready Gmail compose URL.
"""

from __future__ import annotations

import hashlib
import secrets
import urllib.parse
from typing import Any, Dict, Mapping, Optional, Tuple

from .crm import CrmClient
from .oauth import TokenCipher, access_token_for
from .providers import Drafter, EmailFinder
from .store import Store, Tenant

Response = Tuple[int, Dict[str, Any]]


class ActionError(Exception):
    def __init__(self, status: int, error: str) -> None:
        super().__init__(error)
        self.status = status
        self.error = error


def hash_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode()).hexdigest()


def issue_api_key() -> Tuple[str, str]:
    """Return ``(plaintext, hash)``. Only the hash is stored; the plaintext is shown once."""
    plaintext = "aapk_" + secrets.token_urlsafe(24)
    return plaintext, hash_key(plaintext)


def authenticate(store: Store, headers: Mapping[str, str], body: Dict[str, Any]) -> Tenant:
    """Resolve the bearer key to a tenant and check the request's workspace matches it."""
    auth = {k.lower(): v for k, v in headers.items()}.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise ActionError(401, "missing_bearer")
    tenant = store.tenant_by_api_key_hash(hash_key(auth.split(" ", 1)[1].strip()))
    if tenant is None:
        raise ActionError(401, "invalid_key")
    if body.get("workspaceId") != tenant.workspace_id:
        raise ActionError(403, "workspace_mismatch")
    if body.get("object") != "people" or not body.get("recordId"):
        raise ActionError(400, "bad_request")
    return tenant


def enrich_email(store: Store, crm: CrmClient, cipher: TokenCipher, finder: EmailFinder,
                 headers: Mapping[str, str], body: Dict[str, Any]) -> Response:
    """Find a verified email and make it the primary one on the CRM record.

    Binary contract for the CRM button: 200 with the email, or a non-2xx the button
    shows as "not found". Existing emails are kept; the new one goes first.
    """
    try:
        tenant = authenticate(store, headers, body)
        token = access_token_for(store, cipher, tenant.tenant_id)
        person = crm.fetch_person(token, body["recordId"])
        if person is None or not person.get("linkedin"):
            raise ActionError(404, "no_linkedin")
        email = finder.find(person.get("name", ""), person["linkedin"],
                            person.get("company_domain") or "")
        if not email:
            raise ActionError(404, "not_found")
        existing = [e for e in person.get("emails") or [] if e.lower() != email.lower()]
        crm.patch_person(token, body["recordId"], {"emails": [email, *existing]})
        store.record_self_write(tenant.tenant_id, body["recordId"])
        if store.contact(tenant.tenant_id, body["recordId"]) is not None:
            store.upsert_contact(tenant.tenant_id, body["recordId"], {"work_email": email})
        return 200, {"kind": "ok", "data": {"email": email}}
    except ActionError as exc:
        return exc.status, {"kind": "error", "error": exc.error}


def gmail_compose_url(to: str, subject: str, body: str) -> str:
    """A Gmail compose link with everything filled in (CRLF line breaks)."""
    query = urllib.parse.urlencode(
        {"view": "cm", "fs": "1", "to": to, "su": subject,
         "body": body.replace("\r\n", "\n").replace("\n", "\r\n")},
        quote_via=urllib.parse.quote,
    )
    return f"https://mail.google.com/mail/u/0/?{query}"


def compose_outreach(store: Store, drafter: Drafter, headers: Mapping[str, str],
                     body: Dict[str, Any], sender_name: str = "Your name") -> Response:
    """Draft an email for a known contact and return a Gmail compose URL.

    Refuses contacts we have not extracted yet (no history to write from) and anyone
    marked do-not-contact. The ``to`` address prefers what the CRM shows right now.
    """
    try:
        tenant = authenticate(store, headers, body)
        contact = store.contact(tenant.tenant_id, body["recordId"])
        if contact is None or contact.get("deleted_in_crm_at"):
            raise ActionError(404, "unknown_contact")
        if contact.get("do_not_contact"):
            raise ActionError(409, "do_not_contact")
        if not contact.get("narrative"):
            raise ActionError(409, "not_extracted_yet")
        to: Optional[str] = body.get("latestEmailAddress") or contact.get("work_email")
        if not to:
            raise ActionError(404, "no_email")
        draft = drafter.draft(contact, sender_name)
        return 200, {"kind": "ok", "data": {
            "url": gmail_compose_url(to, draft.subject, draft.body),
            "to": to, "subject": draft.subject, "body": draft.body}}
    except ActionError as exc:
        return exc.status, {"kind": "error", "error": exc.error}

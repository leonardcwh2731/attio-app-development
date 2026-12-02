"""Field ownership between the CRM and the relationship database.

Three kinds of field:

* **Operator fields** (name, email, LinkedIn, do-not-contact): the CRM is the source of
  truth. Copied across on every update.
* **Lockable AI fields** (relationship type, source): our extraction fills them, but an
  operator may correct them in the CRM. A CRM edit sets a lock so the next extraction
  run cannot undo it. Clearing the field in the CRM releases the lock.
* **AI-only fields** (narrative): never read back from the CRM.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .store import Store

OPERATOR_FIELDS = ("full_name", "work_email", "linkedin_url", "do_not_contact")
LOCKABLE_FIELDS = {"relationship_type": "relationship_type_locked", "source": "source_locked"}
AI_ONLY_FIELDS = ("narrative",)


def person_to_fields(person: Dict[str, Any]) -> Dict[str, Any]:
    """Map a CRM person record onto database columns (operator fields only)."""
    emails = person.get("emails") or []
    return {
        "full_name": person.get("name"),
        "work_email": emails[0] if emails else None,
        "linkedin_url": person.get("linkedin"),
        "do_not_contact": 1 if person.get("do_not_contact") else 0,
    }


def _first(value: Any) -> Optional[str]:
    """Multi-select values arrive as lists; the first option is the one we store."""
    if isinstance(value, list):
        return value[0] if value else None
    return value or None


def sync_from_crm(store: Store, tenant_id: str, person: Dict[str, Any]) -> List[str]:
    """Apply a CRM person onto the database. Returns the names of locks that changed."""
    record_id = person["record_id"]
    current = store.contact(tenant_id, record_id) or {}
    update = person_to_fields(person)
    lock_changes: List[str] = []
    for column, lock in LOCKABLE_FIELDS.items():
        crm_value = _first(person.get(column))
        if crm_value is None:
            if current.get(lock):
                update[lock] = 0
                lock_changes.append(f"{lock}=off")
            continue
        # Same value as ours means it is the AI value we wrote back, not an operator edit.
        if crm_value != current.get(column):
            update[column] = crm_value
            if not current.get(lock):
                lock_changes.append(f"{lock}=on")
            update[lock] = 1
    store.upsert_contact(tenant_id, record_id, update)
    return lock_changes


def apply_extraction(store: Store, tenant_id: str, record_id: str,
                     extracted: Dict[str, Any]) -> List[str]:
    """Write AI-extracted fields, skipping any the operator has locked.

    Returns the fields that were skipped because of a lock.
    """
    current = store.contact(tenant_id, record_id) or {}
    update: Dict[str, Any] = {}
    skipped: List[str] = []
    for column, value in extracted.items():
        lock = LOCKABLE_FIELDS.get(column)
        if lock and current.get(lock):
            skipped.append(column)
            continue
        if column in LOCKABLE_FIELDS or column in AI_ONLY_FIELDS:
            update[column] = value
    store.upsert_contact(tenant_id, record_id, update)
    return skipped


def soft_delete(store: Store, tenant_id: str, record_id: str) -> bool:
    """Mark a contact deleted in the CRM. The row stays for audit; it stops being synced."""
    if store.contact(tenant_id, record_id) is None:
        return False
    store.upsert_contact(tenant_id, record_id,
                         {"tracked": 0, "deleted_in_crm_at": store.clock()})
    return True

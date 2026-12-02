"""Queue worker: claim a job safely, dispatch by event type, never auto-retry.

Failure policy: a job that raises is marked ``failed`` and the operator is alerted. It
is not retried on its own. Most failures here are data problems (a record shaped in a
way the code did not expect), and retrying those just repeats the cost and the noise.
A human re-queues it with :meth:`Store.requeue` once the cause is fixed.
"""

from __future__ import annotations

import traceback
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from . import sync
from .crm import CrmClient
from .oauth import TokenCipher, access_token_for
from .providers import Alerter, Extractor
from .store import Job, Store

SELF_WRITE_ECHO_S = 90  # production value
ECHO_PRONE_EVENTS = {"record.updated", "record.merged"}


@dataclass
class WorkerDeps:
    """Everything a job handler may touch."""

    store: Store
    crm: CrmClient
    cipher: TokenCipher
    extractor: Extractor
    alerter: Alerter


def claim_one(store: Store) -> Optional[Job]:
    """Claim the oldest queued job, or return None.

    The claim is a conditional UPDATE (``WHERE id = ? AND status = 'queued'``). Two
    workers may read the same id, but only one UPDATE changes a row; the loser moves on
    to the next id.
    """
    for job_id in store.oldest_queued_ids():
        if store.try_claim(job_id):
            return store.job(job_id)
    return None


def _write_back(deps: WorkerDeps, job: Job, token: str, values: Dict[str, Any]) -> None:
    """Patch the CRM and remember we did, so the update webhook it triggers is ignored."""
    deps.crm.patch_person(token, job.payload["record_id"], values)
    deps.store.record_self_write(job.tenant_id, job.payload["record_id"])


def handle_created(deps: WorkerDeps, job: Job, token: str) -> str:
    """New person in the CRM: add to the database, extract, mark tracked in the CRM."""
    person = deps.crm.fetch_person(token, job.payload["record_id"])
    if person is None:
        return "skipped: not a person record"
    sync.sync_from_crm(deps.store, job.tenant_id, person)
    deps.store.upsert_contact(job.tenant_id, person["record_id"], {"tracked": 1})
    skipped = sync.apply_extraction(deps.store, job.tenant_id, person["record_id"],
                                    deps.extractor.extract(person))
    contact = deps.store.contact(job.tenant_id, person["record_id"]) or {}
    values = {"tracking": True}
    for column in sync.LOCKABLE_FIELDS:
        if column not in skipped and contact.get(column):
            values[column] = [contact[column]]
    _write_back(deps, job, token, values)
    return "created"


def handle_updated(deps: WorkerDeps, job: Job, token: str) -> str:
    """Operator edited the person: copy operator fields, set or release locks."""
    person = deps.crm.fetch_person(token, job.payload["record_id"])
    if person is None:
        return "skipped: not a person record"
    if deps.store.contact(job.tenant_id, person["record_id"]) is None:
        return handle_created(deps, job, token)
    changes = sync.sync_from_crm(deps.store, job.tenant_id, person)
    return "updated" + (f" ({', '.join(changes)})" if changes else "")


def handle_deleted(deps: WorkerDeps, job: Job, token: str) -> str:
    """Record is gone from the CRM: soft-delete. No CRM call (there is nothing to fetch)."""
    found = sync.soft_delete(deps.store, job.tenant_id, job.payload["record_id"])
    return "soft-deleted" if found else "skipped: unknown record"


def handle_merged(deps: WorkerDeps, job: Job, token: str) -> str:
    """Duplicate merged into another record: soft-delete it, re-sync the survivor."""
    sync.soft_delete(deps.store, job.tenant_id, job.payload["record_id"])
    survivor = job.payload.get("merged_into")
    if not survivor:
        return "soft-deleted duplicate"
    person = deps.crm.fetch_person(token, survivor)
    if person is not None:
        sync.sync_from_crm(deps.store, job.tenant_id, person)
    return f"merged into {survivor}"


HANDLERS: Dict[str, Callable[[WorkerDeps, Job, str], str]] = {
    "record.created": handle_created,
    "record.updated": handle_updated,
    "record.deleted": handle_deleted,
    "record.merged": handle_merged,
}


def process(deps: WorkerDeps, job: Job) -> str:
    """Run one claimed job. Raises on failure; :func:`run_once` turns that into ``failed``."""
    record_id = job.payload["record_id"]
    if job.event_type in ECHO_PRONE_EVENTS and deps.store.wrote_recently(
            job.tenant_id, record_id, SELF_WRITE_ECHO_S):
        return "skipped: echo of our own write"
    handler = HANDLERS.get(job.event_type)
    if handler is None:
        return f"skipped: no handler for {job.event_type}"
    token = access_token_for(deps.store, deps.cipher, job.tenant_id)
    return handler(deps, job, token)


def run_once(deps: WorkerDeps) -> Optional[Dict[str, Any]]:
    """Claim and process one job. Returns a short result, or None when the queue is empty."""
    job = claim_one(deps.store)
    if job is None:
        return None
    try:
        note = process(deps, job)
    except Exception as exc:
        deps.store.finish_job(job.id, status="failed", error=f"{type(exc).__name__}: {exc}")
        deps.alerter.alert(
            f"[CRM sync] job {job.id} failed for tenant {job.tenant_id}",
            f"event={job.event_type} record={job.payload.get('record_id')}\n"
            f"{traceback.format_exc()}",
        )
        return {"job": job.id, "event": job.event_type, "status": "failed", "note": str(exc)}
    deps.store.finish_job(job.id, status="complete", note=note)
    return {"job": job.id, "event": job.event_type, "status": "complete", "note": note}


def drain(deps: WorkerDeps, limit: int = 1000) -> list:
    """Process jobs until the queue is empty (or ``limit`` is reached)."""
    results = []
    for _ in range(limit):
        result = run_once(deps)
        if result is None:
            break
        results.append(result)
    return results

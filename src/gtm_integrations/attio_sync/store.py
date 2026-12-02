"""SQLite storage for tenants, the webhook job queue and the relationship database.

Production runs on Postgres. SQLite keeps the demo self-contained and still lets the
tests exercise the two things that matter: a UNIQUE constraint for idempotency and a
conditional UPDATE for a race-safe claim.
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

Clock = Callable[[], float]

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
    tenant_id              TEXT PRIMARY KEY,
    display_name           TEXT NOT NULL,
    crm_system             TEXT NOT NULL DEFAULT 'attio',
    workspace_id           TEXT UNIQUE,
    webhook_secret         TEXT,
    encrypted_access_token TEXT,
    api_key_hash           TEXT UNIQUE,
    api_key_revoked_at     REAL,
    oauth_completed_at     REAL
);
CREATE TABLE IF NOT EXISTS oauth_states (
    state      TEXT PRIMARY KEY,
    tenant_id  TEXT NOT NULL,
    created_at REAL NOT NULL,
    used       INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS jobs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL,
    event_key    TEXT NOT NULL,
    tenant_id    TEXT NOT NULL,
    event_type   TEXT NOT NULL,
    payload      TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'queued'
                 CHECK (status IN ('queued', 'in_progress', 'complete', 'failed')),
    note         TEXT,
    error        TEXT,
    enqueued_at  REAL NOT NULL,
    started_at   REAL,
    completed_at REAL,
    UNIQUE (workspace_id, event_key)
);
CREATE TABLE IF NOT EXISTS contacts (
    tenant_id                TEXT NOT NULL,
    crm_record_id            TEXT NOT NULL,
    full_name                TEXT,
    work_email               TEXT,
    linkedin_url             TEXT,
    do_not_contact           INTEGER NOT NULL DEFAULT 0,
    relationship_type        TEXT,
    relationship_type_locked INTEGER NOT NULL DEFAULT 0,
    source                   TEXT,
    source_locked            INTEGER NOT NULL DEFAULT 0,
    narrative                TEXT,
    tracked                  INTEGER NOT NULL DEFAULT 1,
    deleted_in_crm_at        REAL,
    PRIMARY KEY (tenant_id, crm_record_id)
);
CREATE TABLE IF NOT EXISTS self_writes (
    tenant_id  TEXT NOT NULL,
    record_id  TEXT NOT NULL,
    written_at REAL NOT NULL
);
"""


@dataclass
class Tenant:
    """One client account and its CRM connection."""

    tenant_id: str
    display_name: str
    crm_system: str
    workspace_id: Optional[str]
    webhook_secret: Optional[str]
    encrypted_access_token: Optional[str]


@dataclass
class Job:
    """One queued webhook event."""

    id: int
    workspace_id: str
    event_key: str
    tenant_id: str
    event_type: str
    payload: Dict[str, Any]
    status: str


class Store:
    """Thin wrapper over one SQLite connection. Every contact query is tenant-scoped."""

    def __init__(self, path: str = ":memory:", clock: Clock = time.time) -> None:
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.clock = clock

    # ── tenants ──────────────────────────────────────────────────────────────

    def add_tenant(self, tenant_id: str, display_name: str, *, api_key_hash: str = "",
                   crm_system: str = "attio") -> None:
        """Create the tenant shell an operator prepares before the CRM install."""
        self.conn.execute(
            "INSERT INTO tenants (tenant_id, display_name, crm_system, api_key_hash)"
            " VALUES (?, ?, ?, ?)",
            (tenant_id, display_name, crm_system, api_key_hash or None),
        )

    def bind_workspace(self, tenant_id: str, workspace_id: str, encrypted_token: str,
                       webhook_secret: Optional[str] = None) -> None:
        """Attach a CRM workspace and its encrypted access token to a tenant."""
        self.conn.execute(
            "UPDATE tenants SET workspace_id = ?, encrypted_access_token = ?,"
            " webhook_secret = COALESCE(?, webhook_secret), oauth_completed_at = ?"
            " WHERE tenant_id = ?",
            (workspace_id, encrypted_token, webhook_secret, self.clock(), tenant_id),
        )

    def set_api_key_hash(self, tenant_id: str, key_hash: str) -> None:
        """Store the hash of a newly issued operator-action key (plaintext is never kept)."""
        self.conn.execute("UPDATE tenants SET api_key_hash = ? WHERE tenant_id = ?",
                          (key_hash, tenant_id))

    def set_webhook_secret(self, tenant_id: str, secret: str) -> None:
        """Store the signing secret the CRM issued when the webhook was registered."""
        self.conn.execute("UPDATE tenants SET webhook_secret = ? WHERE tenant_id = ?",
                          (secret, tenant_id))

    def _tenant(self, where: str, value: Any) -> Optional[Tenant]:
        row = self.conn.execute(
            "SELECT tenant_id, display_name, crm_system, workspace_id, webhook_secret,"
            f" encrypted_access_token FROM tenants WHERE {where} = ?", (value,)
        ).fetchone()
        return Tenant(**dict(row)) if row else None

    def tenant(self, tenant_id: str) -> Optional[Tenant]:
        """Look a tenant up by id."""
        return self._tenant("tenant_id", tenant_id)

    def tenant_by_workspace(self, workspace_id: str) -> Optional[Tenant]:
        """The one cross-tenant lookup in the system: workspace id to tenant."""
        return self._tenant("workspace_id", workspace_id)

    def tenant_by_api_key_hash(self, key_hash: str) -> Optional[Tenant]:
        """Resolve an operator-action bearer key (stored only as a hash)."""
        row = self.conn.execute(
            "SELECT tenant_id FROM tenants WHERE api_key_hash = ? AND api_key_revoked_at IS NULL",
            (key_hash,),
        ).fetchone()
        return self.tenant(row["tenant_id"]) if row else None

    # ── oauth state ──────────────────────────────────────────────────────────

    def save_state(self, state: str, tenant_id: str) -> None:
        self.conn.execute("INSERT INTO oauth_states VALUES (?, ?, ?, 0)",
                          (state, tenant_id, self.clock()))

    def consume_state(self, state: str, max_age_s: float) -> Optional[str]:
        """Mark a state nonce used and return its tenant, or None if unknown/old/used."""
        row = self.conn.execute(
            "SELECT tenant_id, created_at FROM oauth_states WHERE state = ? AND used = 0",
            (state,),
        ).fetchone()
        if not row or self.clock() - row["created_at"] > max_age_s:
            return None
        cur = self.conn.execute(
            "UPDATE oauth_states SET used = 1 WHERE state = ? AND used = 0", (state,))
        return row["tenant_id"] if cur.rowcount == 1 else None

    # ── job queue ────────────────────────────────────────────────────────────

    def enqueue(self, *, workspace_id: str, event_key: str, tenant_id: str,
                event_type: str, payload: Dict[str, Any]) -> bool:
        """Insert a job. Returns False when the (workspace, key) pair already exists."""
        try:
            self.conn.execute(
                "INSERT INTO jobs (workspace_id, event_key, tenant_id, event_type, payload,"
                " enqueued_at) VALUES (?, ?, ?, ?, ?, ?)",
                (workspace_id, event_key, tenant_id, event_type, json.dumps(payload),
                 self.clock()),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def oldest_queued_ids(self, limit: int = 5) -> List[int]:
        rows = self.conn.execute(
            "SELECT id FROM jobs WHERE status = 'queued' ORDER BY enqueued_at, id LIMIT ?",
            (limit,),
        ).fetchall()
        return [r["id"] for r in rows]

    def try_claim(self, job_id: int) -> bool:
        """Flip one job from queued to in_progress. Only one caller can win."""
        cur = self.conn.execute(
            "UPDATE jobs SET status = 'in_progress', started_at = ?"
            " WHERE id = ? AND status = 'queued'",
            (self.clock(), job_id),
        )
        return cur.rowcount == 1

    def job(self, job_id: int) -> Job:
        row = dict(self.conn.execute(
            "SELECT id, workspace_id, event_key, tenant_id, event_type, payload, status"
            " FROM jobs WHERE id = ?", (job_id,)).fetchone())
        row["payload"] = json.loads(row["payload"])
        return Job(**row)

    def finish_job(self, job_id: int, *, status: str, note: str = "", error: str = "") -> None:
        self.conn.execute(
            "UPDATE jobs SET status = ?, note = ?, error = ?, completed_at = ? WHERE id = ?",
            (status, note or None, error or None, self.clock(), job_id),
        )

    def requeue(self, job_id: int) -> None:
        """Manual re-queue for a failed job. Nothing calls this automatically."""
        self.conn.execute(
            "UPDATE jobs SET status = 'queued', error = NULL WHERE id = ? AND status = 'failed'",
            (job_id,),
        )

    def job_counts(self) -> Dict[str, int]:
        rows = self.conn.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status")
        return {r["status"]: r["n"] for r in rows}

    # ── self-write echo guard ────────────────────────────────────────────────

    def record_self_write(self, tenant_id: str, record_id: str) -> None:
        self.conn.execute("INSERT INTO self_writes VALUES (?, ?, ?)",
                          (tenant_id, record_id, self.clock()))

    def wrote_recently(self, tenant_id: str, record_id: str, window_s: float) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM self_writes WHERE tenant_id = ? AND record_id = ?"
            " AND written_at >= ? LIMIT 1",
            (tenant_id, record_id, self.clock() - window_s),
        ).fetchone()
        return row is not None

    # ── contacts ─────────────────────────────────────────────────────────────

    def contact(self, tenant_id: str, record_id: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM contacts WHERE tenant_id = ? AND crm_record_id = ?",
            (tenant_id, record_id),
        ).fetchone()
        return dict(row) if row else None

    def upsert_contact(self, tenant_id: str, record_id: str, fields: Dict[str, Any]) -> None:
        """Insert or update a contact. Column names come from code, never from input."""
        cols = sorted(fields)
        existing = self.contact(tenant_id, record_id)
        if existing is None:
            names = ", ".join(["tenant_id", "crm_record_id", *cols])
            marks = ", ".join("?" for _ in range(len(cols) + 2))
            self.conn.execute(f"INSERT INTO contacts ({names}) VALUES ({marks})",
                              [tenant_id, record_id, *[fields[c] for c in cols]])
        elif cols:
            sets = ", ".join(f"{c} = ?" for c in cols)
            self.conn.execute(
                f"UPDATE contacts SET {sets} WHERE tenant_id = ? AND crm_record_id = ?",
                [*[fields[c] for c in cols], tenant_id, record_id],
            )

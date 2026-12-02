# Architecture

Production runs on Attio, FastAPI (Attio service) + Flask (main service) on DigitalOcean App
Platform, Supabase Postgres, Prospeo, Anthropic Claude, Postmark and Google OAuth. This repo
swaps Supabase for SQLite and gives every tool a mock (default) plus a real adapter in
`src/gtm_integrations/adapters/`.

Two independent pieces share this repo:

1. **`attio_sync`** keeps a CRM (Attio) and the relationship database in step, and adds two
   buttons inside the CRM.
2. **`readonly_mcp`** lets an AI assistant (Claude) ask questions about client data without
   any way to change it.

## CRM sync

```mermaid
flowchart LR
    subgraph CRM["Attio"]
        P[Person record]
        B1["App SDK: Enrich<br/>email"]
        B2["App SDK: Compose<br/>outreach"]
    end

    subgraph SVC["FastAPI + Flask on<br/>DigitalOcean App<br/>Platform"]
        OA["/callback<br/>OAuth install"]
        WH["/attio<br/>webhook receiver"]
        Q[("webhook_jobs,<br/>Supabase Postgres<br/>UNIQUE workspace+key")]
        W[worker<br/>claim / dispatch]
        A["/actions/*<br/>bearer auth"]
    end

    DB[("relationship<br/>database<br/>Supabase Postgres")]
    AL[Postmark alert email]

    P -- "native webhook: record.created / updated /<br/>deleted / merged (HMAC signed)" --> WH
    WH -- "verify, resolve tenant,<br/>derive key, enqueue" --> Q
    Q --> W
    W -- "REST API v2 GET" --> P
    W -- "upsert, soft delete,<br/>respect locks" --> DB
    W -- "REST API v2 PATCH<br/>(logged as self-write)" --> P
    W -- "failed job" --> AL
    OA -- "encrypted token" --> DB
    B1 --> A
    B2 --> A
    A -- "Prospeo verified email" --> P
    A -- "Claude draft as<br/>Gmail compose URL" --> B2
```

### Data flow

1. **Install.** The operator creates a tenant shell and sends an install link with a
   one-time `state` nonce. The callback swaps the code for a token, encrypts it
   (AES-256-GCM) and binds the CRM workspace to that tenant. A workspace already bound to a
   different tenant is refused.
2. **Receive.** The CRM POSTs a signed delivery. The receiver checks the HMAC-SHA256 of the
   raw body with a constant-time compare, maps `workspace_id` to a tenant (the only
   cross-tenant lookup in the system), builds an idempotency key and inserts a job. A
   duplicate key is counted as skipped. It returns in milliseconds.
3. **Claim.** The worker picks the oldest queued id and runs
   `UPDATE jobs SET status='in_progress' WHERE id=? AND status='queued'`. Only one worker's
   update changes a row, so two workers never run the same job.
4. **Dispatch.**
   - `record.created`: fetch the record (skip if it is not a person), copy operator fields,
     run AI extraction, write back to the CRM.
   - `record.updated`: copy operator fields; a changed AI field sets its lock.
   - `record.deleted`: soft delete (row kept for audit, no longer synced).
   - `record.merged`: soft delete the duplicate, re-sync the survivor.
5. **Echo guard.** Every write-back is logged. An update that arrives within a short window
   of our own write to the same record is our echo and is skipped.
6. **Failure.** A job that raises is marked `failed` and alerted. Nothing retries it; a human
   re-queues it after fixing the cause.

### Field ownership

| Field kind | Examples | Who wins |
|---|---|---|
| Operator fields | name, email, LinkedIn, do-not-contact | CRM, always |
| Lockable AI fields | relationship type, source | AI until the operator edits it in the CRM; then the operator, until they clear it |
| AI-only fields | narrative | AI; never read back from the CRM |

### Routing

The hosting platform strips the matched prefix before forwarding, so the service declares
`/attio` and `/callback`, not `/webhooks/attio` and `/oauth/callback`.
`routes.PUBLIC_TO_INTERNAL` documents the mapping and a test keeps it honest.

## Read-only MCP server

```mermaid
sequenceDiagram
    participant C as Claude (custom connector)
    participant G as Google OAuth
    participant S as McpServer.handle_http
    participant T as AccessTokens
    participant R as tools (read-only)
    participant L as AuditLog

    C->>G: sign in (via authorize step)
    G-->>T: verified email, token issued only if allowlisted
    C->>S: POST JSON-RPC + Bearer token
    S->>T: check(token)
    T-->>S: email if live AND on allowlist, else None
    alt no email
        S-->>C: 401 + WWW-Authenticate
    else signed in
        S->>R: tools/call(name, args)
        R-->>S: rows (limit clamped to 200)
        S->>S: scrub secret keys and secret-looking strings
        S->>L: record(email, tool, scrubbed args, ok, rows, ms)
        S-->>C: JSON-RPC result
    end
```

- Protocol: MCP "Streamable HTTP", stateless. One JSON-RPC message (or a batch) in,
  `application/json` out. Methods: `initialize`, `ping`, `tools/list`, `tools/call`.
  Notifications get an empty `202`.
- The dataset is loaded into read-only mappings. `tests/test_mcp_no_writes.py` parses the
  tool modules and fails on any write-like call or SQL write keyword.

# GTM Integrations: the CRM and the relationship database stay in sync, and an AI assistant can read client data but never change it

> Part of Relationship Digest, a system I built and run in production for B2B creative agencies. See the [hub repo](https://github.com/leonardcwh2731/relationship-digest).

## The problem

Many agency founders work in a CRM, but the relationship intelligence lives in a separate
database. Without a sync the two drift: an edit made in the CRM never reaches the database,
and the next AI run quietly overwrites what the operator fixed. Operators also want
enrichment and a ready-to-send draft inside the CRM they already use. And letting an AI
assistant look at client data is risky unless it is read-only, signed-in and logged.

## What this does

- **Receives** native Attio webhooks, checks the HMAC over the raw body, and queues each new
  record once, even when the CRM retries.
- **Syncs** creates, updates, deletes and merges into the relationship database with a
  race-safe worker, soft deletes and an echo guard for our own write-backs.
- **Locks** the AI-classified fields (relationship type, source) once the operator corrects them
  in the CRM, so the next extraction cannot undo it.
- **Adds** two Attio App SDK buttons: find a verified email, and draft an outreach email (Claude)
  that opens pre-filled in Gmail.
- **Serves** a read-only MCP server for Claude (custom connector): Google sign-in with an allowlist, 200-row
  cap, secret scrubbing, an audit row per call, and a test that fails on any write.

## How it works

```mermaid
%%{init: {"htmlLabels": false, "flowchart": {"htmlLabels": false}}}%%
flowchart LR
    ATT["Contact in<br/>the CRM<br/>(Attio)"] -->|"signed<br/>notice"| WH["Check it is<br/>real, then<br/>queue it"]
    WH --> Q[("Waiting list<br/>of changes")]
    Q --> W["Handle one<br/>change at<br/>a time"]
    W -->|"read and<br/>write back"| ATT
    W -->|"save, keep<br/>your fixes"| DB[("Relationship<br/>database")]
    W -->|"if it fails"| AL["Email an<br/>alert<br/>(Postmark)"]
    BTN["Buttons in<br/>the CRM"] -->|"secret key"| E1["Find a<br/>verified<br/>email"]
    BTN -->|"secret key"| D1["Write draft<br/>(Claude)"]
    E1 & D1 --> ATT
    AI["AI assistant<br/>(Claude)"] -->|"Google<br/>sign-in"| MCP["Read-only<br/>question<br/>service"]
    MCP -->|"reads"| DB
    MCP --> LOG[("Log every<br/>question")]
```

In this repo Supabase is replaced by SQLite and every external tool has a mock, so the
demo runs with no accounts. The real adapters live in `src/gtm_integrations/adapters/`.

1. **Connect the CRM.** The agency installs the Attio app. The access key it grants is stored
   encrypted, and one CRM workspace can only belong to one agency. (Production attaches the
   install to a row the operator prepared for the agency; this repo uses a single-use install
   link instead.)
2. **Check it is real, then queue it.** Attio sends a signed change notice. The service checks
   the signature, works out which agency the workspace belongs to, and adds the change to the
   waiting list. Attio's notices carry no id, so the service builds its own, and a retried
   new-record notice is recognised and skipped.
3. **Handle one change at a time.** A worker takes the next change in a way that guarantees no
   two workers take the same one, then reads and writes back to Attio as the change requires.
   If it fails, an alert email goes out (Postmark) and the change waits for a person.
4. **Keep your fixes.** Fields the operator owns always follow the CRM. The AI-classified
   relationship type and source are locked once the operator sets them in the CRM, so the next
   AI run cannot undo them. AI-only fields are never read back.
5. **Buttons in the CRM.** Two Attio buttons call the service: one finds a verified email, the
   other has Claude draft the outreach, which opens ready to send in Gmail. In production the
   email button runs the shared email waterfall (Reverse Contact, then Hunter, each address
   checked by BounceBan, through the Monid gateway). This repo ships a Prospeo adapter as an
   optional stand-in; it is not the production path.
6. **Read-only question service.** Claude connects as a custom connector. The user signs in with
   Google, and only an approved email is let in. Every question is answered read-only and
   logged.

More detail: [docs/architecture.md](docs/architecture.md).

## Results in production

The Attio app is used in production by a client agency. Edits made in the CRM reach the
relationship database, enrichment and drafting run from buttons inside the CRM, and the
operator asks an AI assistant about client data over the read-only MCP server. The lessons that shaped the code are in [CHANGELOG.md](CHANGELOG.md).

## Run it in 2 minutes

```bash
pip install -e .
python examples/run_demo.py
```

No keys, no network. Everything runs on synthetic fixtures in `data/sample/`
(`python scripts/make_sample_data.py` regenerates them). Part of the demo output:

```text
=== 2. Native Attio webhooks arrive (verify, resolve tenant, enqueue) =====
  record.created rec-001                       -> 200 {'queued': 1, 'skipped_duplicate': 0, 'rejected': 0}
  same delivery retried by the CRM             -> 200 {'queued': 0, 'skipped_duplicate': 1, 'rejected': 0}
  batch: rec-002 + rec-003                     -> 200 {'queued': 2, 'skipped_duplicate': 0, 'rejected': 0}
  record.created (a company)                   -> 200 {'queued': 1, 'skipped_duplicate': 0, 'rejected': 0}
  body altered after signing                   -> 401 {'error': 'bad_signature'}
  unknown workspace                            -> 200 {'queued': 0, 'skipped_duplicate': 0, 'rejected': 1}
  record.created rec-006                       -> 200 {'queued': 1, 'skipped_duplicate': 0, 'rejected': 0}
  queue now: {'queued': 5}

=== 3. Worker drains the queue ============================================
  job  1  record.created  complete  created
  job  2  record.created  complete  created
  job  3  record.created  complete  created
  job  4  record.created  complete  skipped: not a person record
  job  5  record.created  failed    CRM returned 500 on write

=== 4. Our own write-back fires an update webhook (echo) ==================
  record.updated rec-001                       -> 200 {'queued': 1, 'skipped_duplicate': 0, 'rejected': 0}
  job  6  record.updated  complete  skipped: echo of our own write

=== 5. Operator corrects a field in the CRM -> lock =======================
  operator sets type = client                  -> 200 {'queued': 1, 'skipped_duplicate': 0, 'rejected': 0}
  job  7  record.updated  complete  updated (relationship_type_locked=on)
  nightly AI extraction skipped ['relationship_type']; stored type stays 'client' (locked=1)

=== 7. Failed jobs are alerted, never auto-retried ========================
  queue: {'complete': 8, 'failed': 1}
  ALERT: [CRM sync] job 5 failed for tenant tenant-a

=== 9. Read-only MCP server (what Claude sees as a custom connector) ======
  no token                       -> 401
  Google sign-in, not allowlisted -> token issued: False
  Google sign-in, allowlisted    -> token issued: True
  initialize                     -> gtm-readonly-mcp protocol 2025-06-18
  tools/list                     -> ['list_clients', 'get_contact', 'outcome_metrics']
  list_clients (first row)       -> {'client_id': 'client-1', 'name': 'Demo Agency A', 'crm': 'attio', 'contacts': 23}
    note: dashboard_token was scrubbed from the reply
  outcome_metrics(Demo Agency A) -> {'client': 'Demo Agency A', 'suggested': 21, 'reached_out': 13, 'replied': 3, 'meetings': 3, 'bounced': 1, 'reply_rate_of_reached': 0.231}
  get_contact(query='an', limit=5000) -> 4 rows, limit clamped to 200; first: Andrew Lloyd
  delete_contact                 -> isError=True: Unknown tool 'delete_contact'.

  audit log:
    operator@example.com   list_clients     ok=1 rows=3 args={}
    operator@example.com   outcome_metrics  ok=1 rows=0 args={"client": "Demo Agency A"}
    operator@example.com   get_contact      ok=1 rows=4 args={"client": "client-3", "query": "an", "limit": 5000}
    operator@example.com   delete_contact   ok=0 rows=0 args={"id": 1}
```

Tests: `pip install -e ".[dev,crypto]" && pytest -q` (44 tests, no network: real adapters are checked with a fake HTTP opener).

## Design decisions

- **Enqueue, then work.** The receiver returns in milliseconds and a queue row survives
  restarts; the cost is a few seconds of lag and a worker to watch. ([1](docs/decisions.md#1-the-receiver-only-enqueues-a-worker-does-the-work))
- **No automatic retries.** Most failures were data problems, so retries only repeated the
  spend; the cost is a manual re-queue for real transient errors. ([4](docs/decisions.md#4-failed-jobs-alert-and-stay-failed))
- **Operator-pin locks.** Corrections survive the next AI run; the cost is that a locked
  field stops improving until the operator clears it. ([5](docs/decisions.md#5-operator-pin-locks-on-ai-fields))

## What I'd do next

- Add a stall monitor that re-queues jobs stuck `in_progress` after a worker crash.
- Send the operator's lock changes to a small audit table so "who decided this value" is
  answerable per field.
- Support a second CRM behind the same `CrmClient` interface (the queue already carries the
  CRM name per tenant).

## Stack

- **Production:** Attio (REST API v2, native webhooks, App SDK actions), FastAPI service for
  Attio OAuth + webhooks, Flask main service, both on DigitalOcean App Platform; Supabase
  Postgres; Reverse Contact, Hunter and BounceBan via Monid (email); Anthropic Claude
  (drafts); Postmark (alerts); Google OAuth (MCP sign-in); MCP Streamable HTTP for a
  claude.ai custom connector.
- **This repo:** Python 3.9+ standard library at runtime (`cryptography` optional for
  AES-256-GCM), Prospeo as an optional email adapter, SQLite in place of Supabase, mocks for
  every tool by default, pytest, ruff, GitHub Actions, gitleaks.

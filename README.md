# Attio App Development: edits made in Attio reach the relationship database, and email finding and drafts run from buttons inside the CRM

> Part of Relationship Digest, a system I built and run in production for B2B creative agencies. See the [hub repo](https://github.com/leonardcwh2731/relationship-digest).

## The problem

Many agency founders work in a CRM, but the relationship intelligence lives in a separate
database. Without a sync the two drift: an edit made in the CRM never reaches the database,
and the next AI run quietly overwrites what the operator fixed. Operators also want a
verified email and a ready-to-send draft inside the CRM they already use, not in a second tool.

## What this does

- **Receives** native Attio webhooks, checks the HMAC over the raw body, and queues each new
  record once, even when the CRM retries.
- **Syncs** creates, updates, deletes and merges into the relationship database with a
  race-safe worker, soft deletes and an echo guard for our own write-backs.
- **Locks** the AI-classified fields (relationship type, source) once the operator corrects them
  in the CRM, so the next extraction cannot undo it.
- **Adds** two Attio App SDK buttons: find a verified email (Reverse Contact, then Hunter,
  checked by BounceBan, through Monid), and draft an outreach email (Claude) that opens
  pre-filled in Gmail.
- **Alerts** the operator by email (Postmark) when a change fails, instead of retrying it.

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
    E1 --> ATT
    D1 -->|"opens in"| GM["Gmail<br/>compose"]
```

In this repo Supabase is replaced by SQLite and every external tool has a mock, so the
demo runs with no accounts. The real adapters live in `src/attio_app/adapters/`.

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
5. **Buttons in the CRM.** Two Attio buttons call the service with a per-agency secret key.
   **Find a verified email** runs the shared email waterfall: Reverse Contact first, then
   Hunter, every address checked by BounceBan, all through the Monid gateway. Only a BounceBan
   "good" address is written back, as the new primary email; existing emails are kept.
   **Write draft** has Claude write the outreach, which opens ready to send in Gmail.

Where this repo simplifies production: the extraction step is a mock, the email button reads
the company domain from the CRM record (production reads the one stored in the database), and
production's waterfall also re-checks an address already on file on the person's own company
domain. More detail: [docs/architecture.md](docs/architecture.md).

## Results in production

The Attio app is used in production by a client agency. Edits made in the CRM reach the
relationship database, and email finding and drafting run from buttons inside the CRM. The
lessons that shaped the code are in [CHANGELOG.md](CHANGELOG.md).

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

=== 8. Attio App SDK actions (operator buttons inside Attio) ==============
  enrich email (tenant A key)   -> 200 {'kind': 'ok', 'data': {'email': 'mario.hernandez.new@example.com'}}
  enrich email (wrong key)      -> 401 {'kind': 'error', 'error': 'invalid_key'}
  enrich email (B key, A's ws)  -> 403 {'kind': 'error', 'error': 'workspace_mismatch'}
  compose outreach              -> 200 to=mario.hernandez.new@example.com
    subject: Catching up, Mario
    url:     https://mail.google.com/mail/u/0/?view=cm&fs=1&to=mario.hernandez.new%40exampl...
```

Tests: `pip install -e ".[dev,crypto]" && pytest -q` (36 tests, no network: real adapters are
checked with a fake HTTP opener).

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
  Postgres; Reverse Contact, Hunter and BounceBan through the Monid gateway (email); Anthropic
  Claude (drafts); Postmark (alerts); Gmail compose links.
- **This repo:** Python 3.9+ standard library at runtime (`cryptography` optional for
  AES-256-GCM), SQLite in place of Supabase, mocks for every tool by default, pytest, ruff,
  GitHub Actions, gitleaks. The read-only MCP server that used to live here is now its own
  repo: [mcp-server-development](https://github.com/leonardcwh2731/mcp-server-development).

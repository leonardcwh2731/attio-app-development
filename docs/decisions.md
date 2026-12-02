# Design decisions

## 1. The receiver only enqueues; a worker does the work

**Choice.** The webhook handler verifies, resolves the tenant, inserts one row and returns.
Fetching the record, extraction and writing back happen in a separate worker.

**Why.** The CRM retries any delivery that is slow to get a 2xx. If the handler did the
real work (several API calls and an LLM call), slow deliveries would be retried while still
running, and a crash mid-way would lose the event. A queue row survives restarts.

**Trade-off.** Changes reach the database seconds later, not instantly, and there is one
more moving part (the worker) to watch.

## 2. A derived idempotency key, different for creates and updates

**Choice.** `record.created` uses `sha256(workspace|object|record|event_type)`. Other events
add a per-delivery nonce. The queue has `UNIQUE (workspace_id, event_key)`.

**Why.** Native deliveries carry no event id, so the key has to be built. A create happens
once per record, so hashing its identity turns retries into skipped duplicates. An update
body only names the record, not the new value, so two real edits look byte-identical;
hashing them would silently drop the second edit.

**Trade-off.** A retried update can run twice. The update handlers are written to be
idempotent (the same input produces the same row), so that is safe, just a little wasteful.

## 3. Race-safe claim with a conditional UPDATE, not a lock table

**Choice.** `UPDATE jobs SET status='in_progress' WHERE id=? AND status='queued'` and check
the row count.

**Why.** It works on any SQL store, including the Supabase client, which does not
expose `SELECT ... FOR UPDATE`. Two workers may read the same id; only one update changes a row.

**Trade-off.** A worker that dies after claiming leaves the job `in_progress`. Neither
production nor this repo recovers it automatically; a person re-queues it.

## 4. Failed jobs alert and stay failed

**Choice.** No automatic retries. A failure is recorded with the error and the operator gets
a Postmark alert email. Re-queueing is a manual call.

**Why.** Most failures were data problems (a record shaped in an unexpected way), not
network blips. Retrying those repeats the API and LLM spend and multiplies the alerts.

**Trade-off.** A genuine transient error needs a human click to recover.

## 5. Operator-pin locks on AI fields

**Choice.** When the operator changes an AI-classified field in the CRM, the database stores
the value and sets a `<field>_locked` flag. Extraction skips locked fields. Clearing the
field in the CRM releases the lock. In this repo a CRM value equal to what we already hold
does not lock, because that is our own write coming back. Production locks on any value in
the CRM field and relies on the echo guard to skip our own write-backs.

**Why.** Without it, the next AI extraction silently undid the operator's corrections.

**Trade-off.** A locked field no longer improves when new evidence arrives. The operator
has to clear it to hand it back to the AI.

## 6. Read-only by construction for the MCP server, checked by a test

**Choice.** Tools read from immutable mappings, sign-in is Google OAuth and requires a
verified, allowlisted email, replies are capped at 200 rows and scrubbed, every call is logged, and a
test fails if a tool module contains a write.

**Why.** Giving an assistant access to client data is only acceptable if it cannot change
anything and every question is traceable. A test is a stronger promise than a code review
comment.

**Trade-off.** Any write (even a harmless one) needs a separate, deliberate path outside
this server.

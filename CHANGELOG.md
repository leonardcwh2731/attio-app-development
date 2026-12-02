# Changelog

Lessons from running the production version, anonymised. Each entry says what changed and why.

## 2026-10-22 - MCP server moves to sign-in with an allowlist
The first version accepted a long access token in the connector URL. A URL is easy to paste
into the wrong place, so access moved to Google OAuth sign-in (the claude.ai custom connector flow): short-lived tokens stored
only as hashes, and a token is refused unless its email is on an allowlist. Removing someone
from the list cuts access at once.

## 2026-10-21 - Read-only MCP server for an AI assistant
Added a small MCP server so the operator can ask an assistant about clients and outcomes.
Every tool only reads; a test fails if a tool module contains a write call. Replies are
capped at 200 rows, secret columns are dropped, and every call is logged.

## 2026-07-20 - Self-write echo guard
Our worker writes back to the CRM, which fires an update webhook, which queued a job that
wrote back again. Three days before this fix, one workspace's queue filled with our own echoes and burned enrichment
credits. Every write-back is now logged, and an update for the same record inside a short
window is skipped. Real edits outside the window still sync.

## 2026-05-07 - Update and delete events
The sync only handled creates. It now dispatches updates, deletes and merges. Deletes are
soft (the row is kept for audit). Update events got a per-delivery key because two different
edits produce identical webhook bodies.

## 2026-05-07 - Operator-pin locks
A nightly AI extraction overwrote relationship types an operator had corrected in the CRM.
A CRM edit to an AI field now locks it until the operator clears it.

## 2026-05-07 - Derived idempotency key
Native Attio webhooks carry no event id, and the CRM retries slow deliveries. The receiver now
builds a key from workspace, object, record and event type, with a UNIQUE constraint on the
queue, so retries become skipped duplicates.

## 2026-05-07 - Routes declared without their public prefix
The hosting platform strips the matched path prefix before forwarding. Routes declared with
the full public path passed every local test and returned 404 in production. Routes are now
declared as the service receives them, with the public mapping documented and tested.

## 2026-05-07 - Failed jobs alert instead of retrying
Early retries repeated the same data error and its API spend several times. Failed jobs now
stay failed, the operator gets a Postmark alert with the traceback, and re-queueing is manual.

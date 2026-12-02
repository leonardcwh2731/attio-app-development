# Changelog

Lessons from running the production version, anonymised. Each entry says what changed and why.

## 2026-12-02 - Find email button runs the new email waterfall
The button now asks Reverse Contact first, then Hunter, and checks every address with
BounceBan before writing it, all through one Monid key. Only a BounceBan "good" address is
written back, because a catch-all domain accepts any address and a "risky" verdict is not
proof the email will be delivered. The button's contract did not change: an email, or
"not found".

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
An AI extraction overwrote relationship types an operator had corrected in the CRM.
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

"""Two-way sync between a CRM (Attio-shaped) and a relationship database.

Pieces, in the order a record travels:

* :mod:`.oauth`    - install flow and encrypted token storage.
* :mod:`.webhook`  - signed webhook receiver that only verifies and enqueues.
* :mod:`.worker`   - race-safe job claim and dispatch by event type.
* :mod:`.sync`     - field mapping, soft delete and operator-pin locks.
* :mod:`.actions`  - operator actions called from inside the CRM.
"""

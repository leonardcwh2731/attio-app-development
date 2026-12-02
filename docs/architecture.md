# Architecture

Production runs on Attio, FastAPI (Attio service) + Flask (main service) on DigitalOcean App
Platform, Supabase Postgres, the email waterfall (Reverse Contact, then Hunter, checked by
BounceBan, through Monid), Anthropic Claude, Postmark and Google OAuth. This repo swaps
Supabase for SQLite and gives every tool a mock (default) plus a real adapter in
`src/gtm_integrations/adapters/`. Its email adapter is Prospeo, an optional stand-in for the
waterfall.

Two independent pieces share this repo:

1. **`attio_sync`** keeps a CRM (Attio) and the relationship database in step, and adds two
   buttons inside the CRM.
2. **`readonly_mcp`** lets an AI assistant (Claude) ask questions about client data without
   any way to change it.

## CRM sync

```mermaid
%%{init: {"htmlLabels": false, "flowchart": {"htmlLabels": false}}}%%
flowchart LR
    subgraph CRM["Attio"]
        P["Contact<br/>record"]
        B1["Find email<br/>button"]
        B2["Draft email<br/>button"]
    end

    subgraph SVC["Our service"]
        OA["Connect<br/>the CRM"]
        WH["Check it is<br/>real, then<br/>queue it"]
        Q[("Waiting<br/>list, each<br/>change once")]
        W["Handle one<br/>change at<br/>a time"]
        A["Check the<br/>button key"]
    end

    DB[("Relationship<br/>database")]
    AL["Email an<br/>alert<br/>(Postmark)"]

    P -->|"signed<br/>notice"| WH
    WH -->|"add once"| Q
    Q --> W
    W -->|"read the<br/>contact"| P
    W -->|"save, keep<br/>your fixes"| DB
    W -->|"write back,<br/>note it"| P
    W -->|"if it fails"| AL
    OA -->|"save key,<br/>encrypted"| DB
    B1 --> A
    B2 --> A
    A -->|"verified<br/>email"| P
    A -->|"draft opens<br/>in Gmail<br/>(Claude)"| B2
```

### Data flow

1. **Connect the CRM.** The operator sets up the agency and sends an install link that works
   once (production instead attaches the install to the row the operator prepared, with no
   single-use link). When the agency approves, the service stores the access key encrypted and ties that
   CRM workspace to the agency. A workspace already tied to another agency is refused.
2. **Check it is real, then queue it.** Attio sends a signed change notice. The service checks
   the signature against the exact message, works out which agency the workspace belongs to
   (the only lookup that crosses agencies), builds a key for the change and adds it to the
   waiting list. A change already on the list is counted as skipped. This takes milliseconds.
3. **Handle one change at a time.** A worker takes the oldest waiting change and marks it as
   taken only if no one else already has, so two workers never handle the same change.
4. **What each change does.**
   - New contact: read it from Attio (skip it if it is not a person), copy the operator's
     fields, run the AI extraction, write back to the CRM.
   - Edited contact: copy the operator's fields; relationship type or source set by the
     operator gets locked.
   - Deleted contact: hide it (kept for the record, no longer synced).
   - Merged contacts: hide the duplicate, sync the one that was kept.
5. **Ignore our own echo.** Every write back is noted. An edit notice that arrives soon after
   our own write to the same contact is our echo and is skipped.
6. **If it fails.** A change that fails is marked failed and an alert email goes out. Nothing
   retries it; a person re-queues it after fixing the cause.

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
    participant C as Claude
    participant G as Google sign-in
    participant S as Our service
    participant T as Access check
    participant R as Read-only tools
    participant L as Activity log

    C->>G: Sign in
    G-->>T: Confirmed email, pass given only if approved
    C->>S: Ask a question, with the pass
    S->>T: Is this pass valid?
    T-->>S: Yes and the email, or no
    alt Not signed in
        S-->>C: Refuse and ask to sign in
    else Signed in
        S->>R: Run the tool
        R-->>S: Results, at most 200 rows
        S->>S: Hide anything secret
        S->>L: Record who asked what
        S-->>C: Send the answer
    end
```

- **Sign in:** Claude signs in through Google, and a pass is given only to an approved email.
- **Ask a question:** each question carries the pass. Without a valid pass the service refuses
  and asks Claude to sign in.
- **Run the tool:** the tools can only read. Answers are capped at 200 rows, anything that looks
  secret is hidden, and every question is recorded in the activity log. A test
  (`tests/test_mcp_no_writes.py`) fails if any tool tries to change data.

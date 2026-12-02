"""The tools the MCP server exposes. Every one of them only reads.

A test (``tests/test_mcp_no_writes.py``) parses this module and fails on any call named
insert / update / upsert / delete, or any SQL write keyword in a string. Adding a write
tool is meant to be a separate, deliberate decision, not something slipped in here.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Tuple

from .dataset import Dataset

MAX_ROWS = 200  # production value: hard ceiling on rows in any reply

REACHED = ("reached_out", "replied", "meeting", "bounced")
REPLIED = ("replied", "meeting")


class ToolError(Exception):
    """A problem the caller can fix (bad argument, unknown client)."""


def _limit(args: Mapping[str, Any], default: int = 50) -> int:
    try:
        value = int(args.get("limit", default))
    except (TypeError, ValueError) as exc:
        raise ToolError("limit must be a number") from exc
    return max(1, min(value, MAX_ROWS))


def _client(ds: Dataset, value: Any) -> Mapping[str, Any]:
    wanted = str(value or "").strip().lower()
    for client in ds.clients:
        if wanted in (client["client_id"].lower(), client["name"].lower()):
            return client
    raise ToolError(f"Unknown client {value!r}. Call list_clients first.")


def list_clients(ds: Dataset, args: Mapping[str, Any]) -> Dict[str, Any]:
    """Every client with its CRM and how many contacts it has."""
    rows = []
    for client in ds.clients[: _limit(args)]:
        count = sum(1 for c in ds.contacts if c["client_id"] == client["client_id"])
        rows.append({**client, "contacts": count})
    return {"clients": rows, "count": len(rows)}


def get_contact(ds: Dataset, args: Mapping[str, Any]) -> Dict[str, Any]:
    """Contacts for one client matching a name or email fragment."""
    client = _client(ds, args.get("client"))
    needle = str(args.get("query") or "").strip().lower()
    if len(needle) < 2:
        raise ToolError("query needs at least 2 characters")
    hits: List[Mapping[str, Any]] = [
        c for c in ds.contacts
        if c["client_id"] == client["client_id"]
        and (needle in c["full_name"].lower() or needle in c["work_email"].lower())
    ]
    limit = _limit(args, 20)
    return {"client": client["name"], "contacts": [dict(c) for c in hits[:limit]],
            "truncated": len(hits) > limit}


def outcome_metrics(ds: Dataset, args: Mapping[str, Any]) -> Dict[str, Any]:
    """Suggested / reached out / replied / meetings / bounced counts for one client."""
    client = _client(ds, args.get("client"))
    stages = [c["outcome_stage"] for c in ds.contacts
              if c["client_id"] == client["client_id"] and c.get("suggested_on")]
    suggested = len(stages)
    reached = sum(s in REACHED for s in stages)
    replied = sum(s in REPLIED for s in stages)
    return {
        "client": client["name"],
        "suggested": suggested,
        "reached_out": reached,
        "replied": replied,
        "meetings": stages.count("meeting"),
        "bounced": stages.count("bounced"),
        "reply_rate_of_reached": round(replied / reached, 3) if reached else None,
    }


def _schema(props: Dict[str, Any], required: Tuple[str, ...] = ()) -> Dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(required)}


_LIMIT = {"type": "integer", "description": f"Max rows (1-{MAX_ROWS})."}
_CLIENT = {"type": "string", "description": "Client id or name."}

ToolFn = Callable[[Dataset, Mapping[str, Any]], Dict[str, Any]]

TOOLS: Tuple[Tuple[str, str, Dict[str, Any], ToolFn], ...] = (
    ("list_clients", "List every client and its contact count.",
     _schema({"limit": _LIMIT}), list_clients),
    ("get_contact", "Find a client's contacts by name or email fragment.",
     _schema({"client": _CLIENT, "query": {"type": "string"}, "limit": _LIMIT},
             ("client", "query")), get_contact),
    ("outcome_metrics", "Outcome counts for one client's suggested contacts.",
     _schema({"client": _CLIENT}, ("client",)), outcome_metrics),
)

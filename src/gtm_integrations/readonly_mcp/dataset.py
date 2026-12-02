"""Read-only access to the synthetic dataset the MCP tools answer from.

In production this is a database client that only runs SELECTs. Here it is a JSON file
loaded once into immutable tuples, so a tool cannot change what the next call sees.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Tuple

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "data" / "sample" / "mcp_dataset.json"


@dataclass(frozen=True)
class Dataset:
    clients: Tuple[Mapping[str, Any], ...]
    contacts: Tuple[Mapping[str, Any], ...]


def _freeze(rows: Any) -> Tuple[Mapping[str, Any], ...]:
    return tuple(MappingProxyType(dict(r)) for r in rows)


def load(path: Path = DEFAULT_PATH) -> Dataset:
    """Load the dataset file. Rows come back as read-only mappings."""
    raw = json.loads(Path(path).read_text())
    return Dataset(clients=_freeze(raw["clients"]), contacts=_freeze(raw["contacts"]))

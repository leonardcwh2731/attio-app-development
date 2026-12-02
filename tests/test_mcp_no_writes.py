"""The read-only promise is enforced by a test, not by good intentions."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import gtm_integrations.readonly_mcp as pkg

WRITE_METHODS = {"insert", "update", "upsert", "delete", "executemany", "executescript",
                 "write_text", "write_bytes", "unlink", "rpc"}
WRITE_SQL = re.compile(r"\b(INSERT|UPDATE|UPSERT|DELETE|DROP|ALTER|TRUNCATE)\b")

# Modules that implement or feed tools. security.py writes the audit log by design.
TOOL_MODULES = ("tools.py", "dataset.py", "server.py")


def find_writes(source: str) -> list:
    """Return every write-like call or SQL write keyword in a module's source."""
    hits = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in WRITE_METHODS:
                hits.append(f"line {node.lineno}: .{node.func.attr}(")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            match = WRITE_SQL.search(node.value)
            if match:
                hits.append(f"line {node.lineno}: SQL {match.group(1)}")
    return hits


def test_no_tool_module_contains_a_write():
    base = Path(pkg.__file__).parent
    problems = {name: find_writes((base / name).read_text()) for name in TOOL_MODULES}
    assert problems == {name: [] for name in TOOL_MODULES}, problems


def test_the_scanner_catches_planted_writes():
    planted = (
        "def bad(db):\n"
        "    db.table('contacts').update({'x': 1})\n"
        "    db.execute('DELETE FROM contacts')\n"
    )
    assert len(find_writes(planted)) == 2

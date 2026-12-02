"""Tiny JSON-over-HTTP helper on the standard library."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional

Opener = Callable[..., Any]


def send(method: str, url: str, *, headers: Optional[Dict[str, str]] = None,
         json_body: Any = None, form: Optional[Dict[str, str]] = None,
         opener: Optional[Opener] = None, timeout: float = 15.0) -> Dict[str, Any]:
    """Send one request and return ``{"status": int, "json": Any}``."""
    data = None
    hdrs = {"Accept": "application/json", **(headers or {})}
    if json_body is not None:
        data = json.dumps(json_body).encode()
        hdrs["Content-Type"] = "application/json"
    elif form is not None:
        data = urllib.parse.urlencode(form).encode()
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:  # 4xx/5xx still carry a body worth reading
        raw, status = exc.read(), exc.code
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = None
    return {"status": status, "json": parsed}

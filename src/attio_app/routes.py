"""A tiny WSGI app that wires the handlers to HTTP.

Routes are declared WITHOUT their public prefix. The hosting platform routes
``/webhooks/*`` and ``/oauth/*`` to this service and strips the matched prefix before
forwarding, so ``POST /webhooks/attio`` arrives here as ``POST /attio``. Declaring the
full public path would 404 in production while passing every local test.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Callable, Dict, Iterable, Tuple
from urllib.parse import parse_qs

from . import actions, oauth, webhook
from .crm import CrmClient
from .oauth import TokenCipher
from .providers import Drafter, EmailFinder
from .store import Store

# public path -> path the service actually receives (documented, and checked in tests)
PUBLIC_TO_INTERNAL = {
    "/webhooks/attio": "/attio",
    "/oauth/callback": "/callback",
    "/actions/enrich-email": "/actions/enrich-email",
    "/actions/compose-outreach": "/actions/compose-outreach",
}


@dataclass
class AppDeps:
    store: Store
    crm: CrmClient
    cipher: TokenCipher
    finder: EmailFinder
    drafter: Drafter


def strip_prefix(public_path: str, prefixes: Iterable[str] = ("/webhooks", "/oauth")) -> str:
    """What the ingress does to a public path before it reaches this service."""
    for prefix in prefixes:
        if public_path.startswith(prefix + "/"):
            return public_path[len(prefix):]
    return public_path


def make_app(deps: AppDeps) -> Callable:
    """Build the WSGI callable."""

    def _json(body: bytes) -> Dict[str, Any]:
        try:
            data = json.loads(body or b"{}")
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    def webhook_route(env: Dict[str, Any], body: bytes) -> Tuple[int, Dict[str, Any]]:
        return webhook.receive_webhook(deps.store, body, _headers(env))

    def callback_route(env: Dict[str, Any], body: bytes) -> Tuple[int, Dict[str, Any]]:
        qs = {k: v[0] for k, v in parse_qs(env.get("QUERY_STRING", "")).items()}
        try:
            tenant_id = oauth.handle_callback(deps.store, deps.crm, deps.cipher,
                                              code=qs.get("code", ""), state=qs.get("state"))
        except oauth.OAuthError as exc:
            return 400, {"error": exc.code}
        return 200, {"ok": True, "tenant": tenant_id}

    def enrich_route(env: Dict[str, Any], body: bytes) -> Tuple[int, Dict[str, Any]]:
        return actions.enrich_email(deps.store, deps.crm, deps.cipher, deps.finder,
                                    _headers(env), _json(body))

    def compose_route(env: Dict[str, Any], body: bytes) -> Tuple[int, Dict[str, Any]]:
        return actions.compose_outreach(deps.store, deps.drafter, _headers(env), _json(body))

    routes = {
        ("POST", "/attio"): webhook_route,
        ("GET", "/callback"): callback_route,
        ("POST", "/actions/enrich-email"): enrich_route,
        ("POST", "/actions/compose-outreach"): compose_route,
    }

    def app(environ: Dict[str, Any], start_response: Callable) -> Iterable[bytes]:
        handler = routes.get((environ["REQUEST_METHOD"], environ.get("PATH_INFO", "")))
        length = int(environ.get("CONTENT_LENGTH") or 0)
        body = environ["wsgi.input"].read(length) if length else b""
        status, payload = handler(environ, body) if handler else (404, {"error": "not_found"})
        start_response(f"{status} {HTTPStatus(status).phrase}",
                       [("Content-Type", "application/json")])
        return [json.dumps(payload).encode()]

    app.routes = routes  # type: ignore[attr-defined]
    return app


def _headers(environ: Dict[str, Any]) -> Dict[str, str]:
    out = {k[5:].replace("_", "-").lower(): v for k, v in environ.items()
           if k.startswith("HTTP_")}
    if environ.get("CONTENT_TYPE"):
        out["content-type"] = environ["CONTENT_TYPE"]
    return out

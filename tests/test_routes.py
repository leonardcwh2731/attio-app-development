from __future__ import annotations

import io
import json

from conftest import evt, signed

from gtm_integrations.attio_sync import routes
from gtm_integrations.attio_sync.providers import MockProspeoFinder, TemplateDrafter


def _call(app, method, path, body=b"", headers=None):
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "CONTENT_LENGTH": str(len(body)),
               "wsgi.input": io.BytesIO(body), "QUERY_STRING": ""}
    for k, v in (headers or {}).items():
        environ["HTTP_" + k.upper().replace("-", "_")] = v
    seen = {}
    out = app(environ, lambda status, hdrs: seen.update(status=status))
    return seen["status"], json.loads(b"".join(out))


def test_public_path_reaches_handler_only_after_prefix_is_stripped(env):
    app = routes.make_app(routes.AppDeps(env.store, env.crm, env.cipher,
                                         MockProspeoFinder({}), TemplateDrafter()))
    body, headers = signed([evt("record.created", "r1")])
    internal = routes.strip_prefix("/webhooks/attio")
    assert internal == routes.PUBLIC_TO_INTERNAL["/webhooks/attio"] == "/attio"
    assert _call(app, "POST", internal, body, headers)[0].startswith("200")
    assert _call(app, "POST", "/webhooks/attio", body, headers)[0].startswith("404")


def test_every_documented_public_path_maps_to_a_registered_route(env):
    app = routes.make_app(routes.AppDeps(env.store, env.crm, env.cipher,
                                         MockProspeoFinder({}), TemplateDrafter()))
    registered = {path for _method, path in app.routes}
    for public, internal in routes.PUBLIC_TO_INTERNAL.items():
        assert routes.strip_prefix(public) == internal
        assert internal in registered

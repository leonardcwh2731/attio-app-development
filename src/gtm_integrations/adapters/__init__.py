"""Real adapters for the external tools. All are used in production except `prospeo.py`,
an optional stand-in for the production email waterfall.

Each reads its key from an environment variable and is never used by the demo or tests,
which run on the mocks next to each interface. All HTTP goes through :func:`_http.send` so
tests can inject a fake opener and assert the request shape with no network.
"""

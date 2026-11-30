"""Gemeinsame Vorbereitung für die Tests.

Die Bridge importiert `myjdapi` und `requests`; fehlen die Pakete (z. B. in
einer schlanken Umgebung), werden hier minimale Platzhalter gesetzt, damit
`main`/`myjd` importierbar bleiben. In der CI sind die echten Pakete installiert.
"""

import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _stub_myjdapi():
    try:
        import myjdapi  # noqa: F401
    except ImportError:
        modul = types.ModuleType("myjdapi")
        for name in ("MYJDConnectionException", "MYJDSessionException",
                     "MYJDTokenInvalidException", "MYJDDecodeException"):
            setattr(modul, name, type(name, (Exception,), {}))
        modul.Myjdapi = type("Myjdapi", (), {})
        sys.modules["myjdapi"] = modul


def _stub_requests():
    try:
        import requests  # noqa: F401
    except ImportError:
        modul = types.ModuleType("requests")
        modul.exceptions = types.SimpleNamespace(
            RequestException=type("RequestException", (Exception,), {}))
        modul.adapters = types.SimpleNamespace(DEFAULT_RETRIES=0)
        modul.Session = type("Session", (), {})
        sys.modules["requests"] = modul


_stub_myjdapi()
_stub_requests()

"""Vercel entry point for the image cards.

`GET /api/image?kind=result&race=…&rider=…&v=…` renders a PNG from Supabase.
The bot puts these URLs in its embeds; Discord fetches each once and caches
it, which is why the URL carries a version and the response says immutable.
See `zracing.render.service`.
"""

from __future__ import annotations

import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from zracing.config import Config  # noqa: E402
from zracing.render.service import NotFound, render  # noqa: E402

_store = None


def _get_store(config: Config):
    """Built once per warm instance."""
    global _store
    if _store is None:
        from zracing.storage.supabase_store import SupabaseStore

        _store = SupabaseStore.connect(config.supabase_url, config.supabase_key)
    return _store


class handler(BaseHTTPRequestHandler):  # noqa: N801 - Vercel requires this name
    def do_GET(self) -> None:  # noqa: N802
        query = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        kind = query.pop("kind", "")
        query.pop("v", None)
        try:
            config = Config.from_env()
            store = None if kind == "ping" else _get_store(config)
            body = render(kind, query, store, config.stats_window_days)
        except NotFound:
            self._plain(404, "nothing to draw")
            return
        except (KeyError, ValueError) as exc:
            self._plain(400, f"bad request: {exc}")
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.end_headers()
        self.wfile.write(body)

    def _plain(self, status: int, message: str) -> None:
        body = message.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

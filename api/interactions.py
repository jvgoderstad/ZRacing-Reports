"""Vercel entry point for Discord's interactions endpoint.

Thin on purpose — verify, parse, hand to `zracing.interactions.dispatch`, write
JSON back. Everything worth testing lives in the package.

Set the Interactions Endpoint URL in the Discord developer portal to
`https://<your-deployment>.vercel.app/api/interactions`. Discord validates it by
sending a deliberately bad signature and expecting a 401, so the verification
below is what makes registration succeed.
"""

from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from zracing.bot.handlers import Commands  # noqa: E402
from zracing.config import Config  # noqa: E402
from zracing.interactions import Unauthorized, dispatch, verify  # noqa: E402
from zracing.storage.supabase_store import SupabaseStore  # noqa: E402

_commands: Commands | None = None


def _handlers() -> Commands:
    """Built once per warm instance; Supabase's client is cheap to keep."""
    global _commands
    if _commands is None:
        config = Config.from_env()
        store = SupabaseStore.connect(config.supabase_url, config.supabase_key)
        _commands = Commands(store, config)
    return _commands


class handler(BaseHTTPRequestHandler):  # noqa: N801 - Vercel requires this name
    def _send(self, status: int, payload: dict | None = None) -> None:
        body = json.dumps(payload or {}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's naming
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            verify(
                os.environ.get("DISCORD_PUBLIC_KEY", ""),
                self.headers.get("X-Signature-Ed25519", ""),
                self.headers.get("X-Signature-Timestamp", ""),
                body,
            )
        except Unauthorized:
            self._send(401, {"error": "invalid request signature"})
            return

        self._send(200, dispatch(json.loads(body), _handlers()))

    def do_GET(self) -> None:  # noqa: N802
        self._send(200, {"status": "ZRacing Reports interactions endpoint"})

"""Vercel entry point for Discord's interactions endpoint.

Thin on purpose — verify, parse, hand to `zracing.interactions.dispatch`, write
JSON back. Everything worth testing lives in the package.

`zracing register --endpoint https://<deployment>.vercel.app/api/interactions`
points Discord here. Discord validates the URL by sending a deliberately bad
signature and expecting a 401, so the verification below is what makes that
succeed.

A GET reports which settings this deployment is missing and which public key it
holds, so `zracing doctor` can check Vercel without Vercel credentials. The key
is only echoed when it has the shape of a public key — see `public_key_status`.
"""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from zracing.bot.handlers import Commands  # noqa: E402
from zracing.config import Config  # noqa: E402
from zracing.interactions import (  # noqa: E402
    Unauthorized,
    dispatch,
    misconfigured,
    public_key_status,
    verify,
)

REQUIRED = ("discord_public_key", "supabase_url", "supabase_key")

_commands: Commands | None = None


def _handlers(config: Config) -> Commands:
    """Built once per warm instance; Supabase's client is cheap to keep."""
    global _commands
    if _commands is None:
        from zracing.storage.supabase_store import SupabaseStore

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
        config = Config.from_env()
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            verify(
                config.discord_public_key,
                self.headers.get("X-Signature-Ed25519", ""),
                self.headers.get("X-Signature-Timestamp", ""),
                body,
            )
        except Unauthorized:
            self._send(401, {"error": "invalid request signature"})
            return

        payload = json.loads(body)
        missing = config.missing(*REQUIRED)
        if missing:
            self._send(200, misconfigured(payload, missing))
            return
        self._send(200, dispatch(payload, _handlers(config)))

    def do_GET(self) -> None:  # noqa: N802
        config = Config.from_env()
        if not config.missing(*REQUIRED):
            # Supabase pings this every few minutes (db/timer.sql): building the
            # handlers here keeps a warm instance ready, so a slash command
            # answers inside Discord's three seconds instead of paying a cold
            # start and a fresh database connection first.
            try:
                _handlers(config)
            except Exception:  # a warm-up that fails changes nothing for the GET
                pass
        public_key, problem = public_key_status(config.discord_public_key)
        self._send(
            200,
            {
                "status": "ZRacing Reports interactions endpoint",
                "public_key": public_key,
                "missing": config.missing(*REQUIRED) + ([problem] if problem else []),
            },
        )

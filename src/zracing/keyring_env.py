"""Environment-backed keyring so `zpdatafetch` works in a container.

`zpdatafetch` reads its credentials from the system keyring. Containers have no
system keyring, and the library's own notes flag alternate backends as untested,
so we install a tiny read-only backend that resolves lookups from environment
variables instead. This is the least invasive shim available: it does not touch
the library's config code, only the `keyring` module it delegates to.

Mapping is `(service, key) -> ZRACING_KEYRING__<SERVICE>__<KEY>`, upper-cased,
with the two credentials the project actually needs given explicit aliases:

    zpdatafetch / username       <- ZWIFTPOWER_USERNAME
    zpdatafetch / password       <- ZWIFTPOWER_PASSWORD
    zrdatafetch / authorization  <- ZWIFTRACING_AUTHORIZATION   (phase 2)

Writes are held in memory only. Nothing should be persisting credentials from
inside the container, and a silent no-op write would be worse than an obvious
in-memory one.
"""

from __future__ import annotations

import os

import keyring
from keyring.backend import KeyringBackend

ALIASES: dict[tuple[str, str], str] = {
    ("zpdatafetch", "username"): "ZWIFTPOWER_USERNAME",
    ("zpdatafetch", "password"): "ZWIFTPOWER_PASSWORD",
    ("zrdatafetch", "authorization"): "ZWIFTRACING_AUTHORIZATION",
}


def _env_name(service: str, key: str) -> str:
    slug = "".join(c if c.isalnum() else "_" for c in f"{service}__{key}")
    return f"ZRACING_KEYRING__{slug}".upper()


class EnvKeyring(KeyringBackend):
    """Read credentials from the environment; keep writes in memory."""

    priority = 1.0  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self._memory: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        stored = self._memory.get((service, username))
        if stored is not None:
            return stored
        alias = ALIASES.get((service, username))
        if alias and os.environ.get(alias):
            return os.environ[alias]
        return os.environ.get(_env_name(service, username)) or None

    def set_password(self, service: str, username: str, password: str) -> None:
        self._memory[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self._memory.pop((service, username), None)


def install() -> EnvKeyring:
    """Install the env-backed backend as the process-wide keyring.

    Call this before touching anything in `zpdatafetch`: its `ZP` client reads
    credentials in `__init__` and raises if they are missing.
    """
    backend = EnvKeyring()
    keyring.set_keyring(backend)
    return backend

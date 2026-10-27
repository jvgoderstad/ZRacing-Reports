"""Images on demand: URLs for the bot to put in embeds, and the renderer behind them.

Discord shows an embed image by fetching its URL, so the cards and command
replies point at `api/image.py` on Vercel, which renders from Supabase on
request. Nothing is uploaded or stored.

Discord caches an image by its URL for good, so every URL carries `v`, a short
hash of what the image shows: a revised result gets a new URL and a fresh
image; an unchanged one keeps hitting the cache.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from zracing.config import Config
from zracing.storage.base import Store

KINDS = ("result", "group", "profile", "records", "h2h", "standings", "series", "digest",
         "leaderboard", "form", "monthly", "style", "segment", "preview", "ping")


@lru_cache(maxsize=1)
def design() -> str:
    """A fingerprint of the code that draws and computes the images.

    Discord and Vercel cache an image by its URL for good, so a new design on
    unchanged data would keep showing the old picture. Mixing this into every
    version gives each image a new URL whenever the drawing code changes."""
    root = Path(__file__).resolve().parent.parent
    files = sorted([*root.glob("render/*.py"), *root.glob("ratings/*.py"),
                    root / "monthly.py", root / "digest.py", root / "series.py",
                    root / "signups.py"])
    digest = hashlib.sha1()
    for path in files:
        digest.update(path.read_bytes())
    return digest.hexdigest()[:8]


def version(*parts: object) -> str:
    """A short, stable fingerprint of what an image shows, and of how it is drawn."""
    return hashlib.sha1("|".join(map(str, (design(), *parts))).encode()).hexdigest()[:10]


def image_url(config: Config, kind: str, v: str, **params: Any) -> str | None:
    """Where Discord fetches this image, or None when no public URL is set."""
    if not config.public_url:
        return None
    query = urlencode({"kind": kind, **{k: str(val) for k, val in params.items()}, "v": v})
    return f"{config.public_url.rstrip('/')}/api/image?{query}"


class NotFound(Exception):
    """Nothing to draw for these parameters."""


def render(kind: str, params: dict[str, str], store: Store, window_days: int = 90) -> bytes:
    """Render one image from stored data. Raises NotFound or ValueError.

    `window_days` limits the history cards (profile, records, h2h, standings)
    to recent races, the same window the bot's replies use."""
    from zracing.ratings.window import windowed
    from zracing.render import images

    if kind == "ping":
        return images.ping()
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}")

    if kind == "result":
        race, rider = params["race"], int(params["rider"])
        stored = store.get_result(race, rider)
        if stored is None:
            raise NotFound
        from zracing.ratings.segments import segment_lines

        return images.race_card(stored, store.results_for_race(race), store.all_results(),
                                store.field_for_race(race), segment_lines(store, stored))

    if kind == "group":
        results = store.results_for_race(params["race"])
        if not results:
            raise NotFound
        return images.group_card(results)

    if kind in ("profile", "records"):
        member = store.get_member_by_zwift_id(int(params["rider"]))
        if member is None:
            raise NotFound
        history = windowed(store, window_days)
        if kind == "profile":
            from zracing.ratings.population import load

            return images.profile_card(member, history, days=window_days,
                                       population=load(store))
        from zracing.ratings.records import records

        return images.records_card(records(member, history), history, days=window_days)

    if kind == "h2h":
        from zracing.ratings.standings import head_to_head

        a = store.get_member_by_zwift_id(int(params["a"]))
        b = store.get_member_by_zwift_id(int(params["b"]))
        if a is None or b is None:
            raise NotFound
        history = windowed(store, window_days)
        return images.h2h_card(head_to_head(a, b, history), history, days=window_days)

    if kind == "leaderboard":
        from zracing.ratings.leaderboard import METRICS, leaderboard

        key = params["metric"]
        if key not in METRICS:
            raise ValueError(f"unknown metric {key!r}")
        history = windowed(store, window_days)
        return images.leaderboard_card(key, leaderboard(store.list_members(), history, key),
                                       days=window_days)

    if kind == "form":
        from zracing.config import utcnow
        from zracing.ratings.form import form

        member = store.get_member_by_zwift_id(int(params["rider"]))
        if member is None:
            raise NotFound
        history = windowed(store, window_days)
        return images.form_card(form(member, history, utcnow()), days=window_days)

    if kind == "style":
        from zracing.ratings.population import load
        from zracing.ratings.style import style

        member = store.get_member_by_zwift_id(int(params["rider"]))
        if member is None:
            raise NotFound
        history = windowed(store, window_days)
        return images.style_card(style(member, store.list_members(), history, load(store)),
                                 days=window_days)

    if kind == "preview":
        from zracing.signups import load_preview

        preview = load_preview(params["event"], store)
        if preview is None:
            raise NotFound
        return images.preview_card(preview)

    if kind == "segment":
        from zracing.ratings.segments import board

        sid = int(params["id"])
        segment = store.segments().get(sid)
        if segment is None:
            raise NotFound
        return images.segment_card(segment, board(sid, store.efforts(segment_ids=[sid]),
                                                  store.list_members()))

    if kind == "monthly":
        from zracing.monthly import monthly_data

        start = datetime.fromisoformat(params["month"]).replace(tzinfo=UTC)
        data = monthly_data(store.list_members(), store.all_results(), start)
        if data is None:
            raise NotFound
        return images.monthly_card(data)

    if kind == "series":
        from zracing.ratings.standings import standings
        from zracing.series import by_series

        members = store.list_members()
        groups = by_series(windowed(store, window_days))
        return images.series_overview_card(
            [(name, results, standings(members, results)) for name, results in groups.items()],
            days=window_days)

    if kind == "standings":
        from zracing.ratings.standings import standings
        from zracing.series import by_series

        name = params["series"]
        groups = by_series(windowed(store, window_days))
        if name not in groups:
            raise NotFound
        results = groups[name]
        races = len({s.race_id for s in results})
        return images.standings_card(name, standings(store.list_members(), results), races,
                                     days=window_days)

    # digest
    from zracing.digest import digest_data

    end = datetime.fromisoformat(params["end"]).replace(tzinfo=UTC)
    digest = digest_data(store.list_members(), store.all_results(), end)
    if digest is None:
        raise NotFound
    return images.digest_card(
        digest.start, digest.last_day, digest.rows, wins=digest.wins,
        podiums=digest.podiums, pbs=digest.pbs, group_races=digest.group_races, mixed=digest.mixed,
    )

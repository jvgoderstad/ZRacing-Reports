#!/usr/bin/env python3
"""Step 1 of the build order: prove the data layer.

Fetches one rider from ZwiftPower and prints what came back. It confirms three
separate things, and says which one failed:

  1. credentials are present in the environment,
  2. the keyring shim works in this container,
  3. ZwiftPower login actually works and returns a profile.

Nothing else in the project starts until this is boring.

    docker compose run --rm bot python scripts/prove_data_layer.py 7574336
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from zracing import keyring_env  # noqa: E402
from zracing.providers import mapping  # noqa: E402


def check_environment() -> list[str]:
    wanted = ("ZWIFTPOWER_USERNAME", "ZWIFTPOWER_PASSWORD")
    return [name for name in wanted if not os.environ.get(name)]


def check_keyring() -> tuple[bool, str]:
    """The shim's own test: can `zpdatafetch`'s config read our credentials?"""
    keyring_env.install()
    try:
        from zpdatafetch import Config
    except ImportError as exc:  # pragma: no cover - install problem, not a shim problem
        return False, f"zpdatafetch is not installed: {exc}"

    config = Config()
    config.load()
    if not config.verify_credentials_exist():
        return False, "keyring shim returned nothing — check the env var names"
    return True, f"credentials visible to zpdatafetch (user {config.username[:2]}…)"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zwift_id", type=int, help="a Zwift rider id to fetch")
    parser.add_argument("--races", type=int, default=5, help="how many recent races to summarise")
    args = parser.parse_args()

    missing = check_environment()
    if missing:
        print(f"FAIL  environment: missing {', '.join(missing)}", file=sys.stderr)
        return 2
    print("OK    environment: ZwiftPower credentials present")

    ok, detail = check_keyring()
    print(f"{'OK   ' if ok else 'FAIL '} keyring: {detail}", file=sys.stdout if ok else sys.stderr)
    if not ok:
        return 3

    from zracing.providers.zwiftpower import _fetch_profile

    try:
        payload = _fetch_profile(args.zwift_id)
    except Exception as exc:
        print(f"FAIL  fetch: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 4

    rows = payload.get("data") or []
    if not rows:
        print("FAIL  fetch: login succeeded but the profile is empty", file=sys.stderr)
        print("      the rider may have no ZwiftPower results, or may not exist", file=sys.stderr)
        return 5

    print(f"OK    fetch: {len(rows)} race rows for {args.zwift_id}\n")
    print(json.dumps(rows[-1], indent=2)[:2000])

    print("\nmost recent races, as this project reads them:")
    for row in rows[-args.races:][::-1]:
        detection = mapping.detection_from_profile_row(row, args.zwift_id)
        if detection is None:
            print("  (row with no event id — skipped)")
            continue
        when = detection.started_at.strftime("%Y-%m-%d %H:%M") if detection.started_at else "?"
        print(f"  {detection.race_id:>10}  {when}  {detection.event_title[:48]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

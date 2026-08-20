# ZRacing Reports

A Discord bot for a small private group. When a member finishes a Zwift race,
the bot posts a report card with their result. iRacing-style, five mates instead
of fifty thousand.

```
🏁  ZHR Morning Race — Watopia Figure 8
    Cat B · 34.2 km · 19 Aug

    P4 / 41                 +18 pts
    +0:12 to winner

    268 W · 3.6 W/kg · NP 281
    20m 291 W  ·  5m 348 W  ·  1m 512 W

    Beat @sondre by 4s  ·  Season: 3rd, 11 races
    ⚠︎ provisional
```

Races only. No live data, no training metrics, no onboarding flow, and no custom
Elo — phase 2 brings vELO, which does rating properly against the whole field.

## Status

Phase 1 (ZwiftPower only) is implemented: provider interface, poller, cards,
revision handling, Clean, seasons, standings and the six slash commands.

Phase 2 (ZwiftRacing vELO) is wired but dormant. `RaceResult` already carries
`velo_*`, the schema already has the columns, the card already renders a vELO
line when one is present, and standings already sort on vELO gained when any
result has it. What is missing is `ZwiftRacingProvider` and an API key, and new
ZwiftRacing keys are not being issued.

## Running it

```sh
cp .env.example .env      # fill in ZwiftPower, Discord and Supabase values
psql "$SUPABASE_CONNECTION_STRING" -f db/schema.sql
docker compose up -d --build
```

On a host that can't comfortably build — a 1GB ARM NAS, anything without a
compiler you want to feed — pull a pre-built image instead. GitHub Actions
builds it for amd64 and arm64 on every push:

```sh
echo "$GHCR_TOKEN" | docker login ghcr.io -u jvgoderstad --password-stdin
docker compose -f docker-compose.ghcr.yml pull
docker compose -f docker-compose.ghcr.yml up -d
```

The login is only needed while the repository is private.

See [docs/synology.md](docs/synology.md) for the Synology path, including the
models Synology excludes from Container Manager.

Before any of that, prove the data layer:

```sh
docker compose run --rm bot python scripts/prove_data_layer.py 7574336
```

It reports on three things separately — credentials present, keyring shim
working, ZwiftPower login working — and prints the most recent races it can see
for that rider. Nothing else starts until this is boring.

To watch a real poll cycle without Discord or Supabase:

```sh
zracing --dry-run 7574336 1234567
```

That runs one cycle against an in-memory store and prints the cards to the
terminal.

### With no hardware at all

There is a second deployment shape that needs nothing switched on: GitHub
Actions runs one poll cycle every 20 minutes, cards post and patch through a
Discord webhook, and the six slash commands are served by a Vercel function via
Discord's HTTP interactions endpoint. Same poller, same revision logic, same
cards — see [docs/serverless.md](docs/serverless.md) for setup and for what it
costs you (schedule drift, and `/recheck` becoming asynchronous).

## How it fits together

```
Docker container
  ├─ discord.py      gateway connection, slash commands
  ├─ APScheduler     20-minute poll cycle
  ├─ zpdatafetch     data layer
  └─ Supabase        state
```

| Module | Does |
|---|---|
| `zracing/providers/base.py` | `ResultsProvider` — the phase boundary |
| `zracing/providers/zwiftpower.py` | phase 1's provider: politeness, caching, backoff |
| `zracing/providers/mapping.py` | ZwiftPower's JSON in our shapes, pure and tested |
| `zracing/poller.py` | the 20-minute cycle, and the silent-failure watchdog |
| `zracing/revision.py` | the +2h/+8h/+24h re-check schedule and PATCH decision |
| `zracing/ratings/clean.py` | Clean, recomputed from history |
| `zracing/ratings/standings.py` | season table, profile, head-to-head |
| `zracing/bot/cards.py` | the card, rendered without needing a gateway |
| `zracing/storage/` | Supabase in production, in-memory in tests |
| `zracing/bot/handlers.py` | the six commands, shared by both front ends |
| `zracing/bot/webhook.py` | posting and patching cards without a gateway |
| `zracing/interactions.py` | Discord HTTP interactions: verify, dispatch |
| `zracing/keyring_env.py` | the container keyring shim |

Everything reaches ZwiftPower through
[`zpdatafetch`](https://github.com/puckdoug/zpdatafetch). There is no scraping
code in this repo and there should never be.

## Commands

| Command | Does |
|---|---|
| `/link <zwift-id>` | Map Discord user to Zwift rider |
| `/profile [@member]` | Season record, Clean, last 5 races |
| `/h2h @member` | Head-to-head record |
| `/standings` | Season table |
| `/season` | Current season status, days remaining |
| `/recheck <race>` | Force a re-poll |

## Result revision

ZwiftPower results are provisional at first. Category enforcement, missing heart
rate, power anomalies and ZADA reviews land hours after the finish, and
positions shift as riders above get removed.

The card is posted as soon as the result appears, marked provisional, and
re-checked at +2h, +8h and +24h. **On change the existing message is patched —
never a second card for the same race.** A member who was in the field and is no
longer in it is read as a DQ, and the card says so. Results go final at 24h, or
as soon as a DQ has held through a second check.

## Clean

Clean is the Safety Rating analogue, and it is ours — nothing else provides it.
Starts at 5.00, rises 0.08 per finish with no flags, drops 0.75 for a power
anomaly or a category enforcement and 1.50 for a DQ. A disciplined rider can
outrank a stronger sloppy one.

It is recomputed from history on every read rather than nudged in place, because
results are revised for a day after the finish: a rider who gains 0.08 at 20:05
and is disqualified at 23:00 has to end up where a DQ leaves them.

Missing HR is exempt by default — a dead strap is not a moral failing. The flag
still shows on the card. Set `CLEAN_EXEMPT_MISSING_HR=false` to score it.

## Coverage, and what this cannot see

- Members need a ZwiftPower account with their Zwift account linked. No
  ZwiftPower registration, no card.
- Some events never appear on ZwiftPower at all. Those races cannot be reported
  by anything in phase 1 and will not appear.
- A race first appears with provisional positions. Expect the card to move.
- Races older than `BACKFILL_WINDOW_HOURS` (48 by default) are never carded, so
  linking a new member does not dump their history into the channel.

If the poller returns nothing for anybody two cycles running, it posts to the
alerts channel rather than failing silently — which is the failure mode that
otherwise looks exactly like a quiet week.

## Development

```sh
pip install -e '.[dev]'
pytest
```

The test suite runs without credentials, without Discord and without Supabase:
the provider takes injectable fetchers, the store has an in-memory
implementation, and the card renders to text.

## Risks worth re-reading before changing anything

- **ZwiftPower is undocumented and will break.** `zpdatafetch` is pinned in
  `pyproject.toml`. Watch the upstream repo; it is MIT, so fork it if it goes
  quiet.
- **`zid` is the event, `zwid` is the rider.** `zpdatafetch` aliases both onto
  one attribute on its profile objects, which is why this project reads event
  ids off the raw JSON rather than the typed side.
- **`flag` in a results row is the rider's nationality**, not a sanction.
- **Phase 2 may never happen.** Phase 1 is built as if it is the whole thing,
  because for now it is.

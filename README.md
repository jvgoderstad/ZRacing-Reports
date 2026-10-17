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

## How it runs

No hardware, nothing to keep switched on — four free services:

```
GitHub Actions    zracing poll, every 20 minutes: detect, card, re-check, patch
Discord webhook   how cards get posted and later patched in place
Vercel            api/interactions.py: the slash commands
Supabase          all state
```

## Setup

Every step ends at the same check: **Actions → setup → Run workflow**. It runs
`zracing doctor`, which tests every secret, the database, both webhooks, the
bot and the Vercel endpoint, and prints the fix for anything wrong. Do the steps
in order, run it, fix the first `FAIL`, repeat.

### 1. Supabase

The project already exists: `ZRacing-Reports` (`dfnutktacqhygwbmhyst`, eu-north-1),
`https://dfnutktacqhygwbmhyst.supabase.co`.

- **SQL Editor →** paste [`db/schema.sql`](db/schema.sql) **→ Run.** It is safe to
  re-run, and re-running it is how upgrades land (this refactor added the
  `poller_state` table).
- **Project Settings → API Keys →** copy the **secret** (service role) key. Not the
  publishable one: RLS is on with no policies, so the publishable key can reach
  nothing — which is the point, and doctor will tell you if you grab the wrong one.

### 2. Discord

In the [developer portal](https://discord.com/developers/applications):

- Create the application → **Bot → Reset Token** → copy it.
- **OAuth2 → URL Generator →** scopes `bot` + `applications.commands` → open the
  URL and add the bot to the server.
- In Discord (with Developer Mode on): right-click the server → **Copy Server ID**.
- Results channel → **Edit Channel → Integrations → Webhooks → New Webhook → Copy
  Webhook URL.** Do the same in a private channel for alerts (optional — alerts
  fall back to the results channel).

A webhook URL is a bearer credential. Treat it like a password.

### 3. GitHub secrets

**Settings → Secrets and variables → Actions → New repository secret:**

| Secret | From |
|---|---|
| `ZWIFTPOWER_USERNAME` | a **separate** ZwiftPower account, not the one you race on |
| `ZWIFTPOWER_PASSWORD` | |
| `SUPABASE_URL` | step 1 |
| `SUPABASE_KEY` | step 1, the secret key |
| `RESULTS_WEBHOOK_URL` | step 2 |
| `ALERTS_WEBHOOK_URL` | step 2, optional |
| `DISCORD_BOT_TOKEN` | step 2 |
| `DISCORD_GUILD_ID` | step 2 |

The application id and public key are read from Discord using the bot token, so
they are not secrets you have to copy.

### 4. Vercel

[vercel.com/new](https://vercel.com/new) → import this repository → add three
environment variables → Deploy. No build settings; `vercel.json` covers it.

| Variable | From |
|---|---|
| `DISCORD_PUBLIC_KEY` | portal → General Information → Public Key |
| `SUPABASE_URL` | step 1 |
| `SUPABASE_KEY` | step 1, the secret key |

### 5. Run setup

**Actions → setup → Run workflow**, with:

- `zwift_id` — your Zwift id, so doctor logs in to ZwiftPower and lists your
  recent races;
- `interactions_url` — `https://<your-project>.vercel.app/api/interactions`.

It registers the slash commands, points Discord at Vercel (Discord rejects
the URL unless signature checking works, so this doubles as a test), then runs
doctor. Green means done. Re-run it any time something looks off, and after
changing a command's definition in `src/zracing/discord_app.py`.

### 6. Link everyone, then switch the schedule on

Each member runs `/link <zwift-id>` in Discord. Then run **Actions → poll → Run
workflow** once and read the log.

Last, uncomment the two `schedule:` lines at the top of
[`.github/workflows/poll.yml`](.github/workflows/poll.yml) and push. It ships off
because every firing bills a full minute even when it does nothing.

## Things to know about this setup

- **20 minutes is a floor, not a promise.** Scheduled workflows drift 5–20
  minutes when GitHub is busy. A card 35 minutes after the finish is the normal
  worst case.
- **Scheduled workflows switch themselves off after 60 days without a push.**
  Silent, and the failure most likely to bite months from now. Push something,
  or re-enable it in the Actions tab.
- **Minutes.** A 20-minute cadence is ~2,160 runs a month, billed per minute
  rounded up — over the 2,000 free minutes of a private repo, and the overrun is
  silent: the poller just stops. Make the repo public (there are no secrets in
  the tree), or widen the cron to `*/30`.
- **`/recheck` is asynchronous.** Discord allows three seconds per command, so it
  flags the result and the next cycle does the fetch. It says so.
- **A cycle that errors does not fail the workflow run.** Errors go to the alerts
  channel instead; a red X on every ZwiftPower hiccup would train you to ignore
  the Actions tab.

## Running it locally

```sh
pip install -e '.[poller,dev]'
cp .env.example .env            # fill in what you have; it is read automatically
zracing doctor --zwift-id 7574336
zracing dry-run 7574336 1234567 # one cycle, in memory, cards printed to the terminal
```

`dry-run` needs ZwiftPower credentials and nothing else — the quickest way to
see what the bot would post.

## Commands

| Command | Does |
|---|---|
| `/link <zwift-id> [@member]` | Map a Discord user to a Zwift rider — yourself, or with `member`, someone else (needs Manage Server) |
| `/profile [@member]` | Season record, Clean, last 5 races |
| `/h2h @member` | Head-to-head record |
| `/standings` | Season table |
| `/season` | Current season status, days remaining |
| `/recheck <race>` | Queue a re-poll for the next cycle |
| `/help` | What the bot does, and every command — only you see it |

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

## Seasons

Computed, not stored. Season 1 started on `SEASON_START` (20 Aug 2026) and each
season runs `SEASON_WEEKS` (6) straight into the next, so there is nothing to
seed and nothing to roll over. Standings count ZwiftPower points within the
season; Clean carries across.

## Coverage, and what this cannot see

- Members need a ZwiftPower account with their Zwift account linked. No
  ZwiftPower registration, no card.
- Some events never appear on ZwiftPower at all. Those races cannot be reported
  by anything in phase 1.
- A race first appears with provisional positions. Expect the card to move.
- Races older than `BACKFILL_WINDOW_HOURS` (48 by default) are never carded, so
  linking a new member does not dump their history into the channel.

If two cycles in a row fail for everybody, the poller posts to the alerts
channel rather than failing silently — the failure mode that otherwise looks
exactly like a quiet week. It says once, and says again when it recovers.

## How it fits together

| Module | Does |
|---|---|
| `zracing/app.py` | the `zracing` command: `doctor`, `register`, `poll`, `dry-run` |
| `zracing/doctor.py` | the setup check |
| `zracing/discord_app.py` | slash command definitions, registration |
| `zracing/providers/base.py` | `ResultsProvider` — the phase boundary |
| `zracing/providers/zwiftpower.py` | phase 1's provider: politeness, caching, backoff |
| `zracing/providers/mapping.py` | ZwiftPower's JSON in our shapes, pure and tested |
| `zracing/poller.py` | one cycle, and the silent-failure watchdog |
| `zracing/revision.py` | the +2h/+8h/+24h re-check schedule and PATCH decision |
| `zracing/seasons.py` | season windows from `SEASON_START` |
| `zracing/ratings/` | Clean, season table, profile, head-to-head |
| `zracing/bot/cards.py` | the card, rendered without needing Discord |
| `zracing/bot/webhook.py` | posting and patching cards |
| `zracing/bot/handlers.py` | the slash commands |
| `zracing/interactions.py` | Discord HTTP interactions: verify, dispatch |
| `zracing/storage/` | Supabase in production, in-memory for tests and `dry-run` |
| `zracing/keyring_env.py` | lets `zpdatafetch` read credentials from the environment |
| `api/interactions.py` | the Vercel function |

Everything reaches ZwiftPower through
[`zpdatafetch`](https://github.com/puckdoug/zpdatafetch). There is no scraping
code in this repo and there should never be.

## Status

Phase 1 (ZwiftPower only) is implemented. Phase 2 (ZwiftRacing vELO) is wired
but dormant: `RaceResult` carries `velo_*`, the schema has the columns, the card
renders a vELO line when one is present, and standings sort on vELO gained when
any result has it. Missing: `ZwiftRacingProvider` and an API key, and new keys
are not being issued. The original design brief is in
[docs/brief.md](docs/brief.md).

## Development

```sh
pip install -e '.[dev]'
ruff check . && pytest
```

The suite runs without credentials, Discord or Supabase: the provider takes
injectable fetchers, the store has an in-memory implementation, and the card
renders to text. CI runs the same on pull requests and on `main`.

## Risks worth re-reading before changing anything

- **ZwiftPower is undocumented and will break.** `zpdatafetch` is pinned in
  `pyproject.toml`. Watch the upstream repo; it is MIT, so fork it if it goes
  quiet.
- **`zid` is the event, `zwid` is the rider.** `zpdatafetch` aliases both onto
  one attribute on its profile objects, which is why this project reads event
  ids off the raw JSON rather than the typed side.
- **`flag` in a results row is the rider's nationality**, not a sanction.
- **Filtering on an embedded table in PostgREST needs `!inner`**, or it filters
  only the embed and returns every parent row. That once made every race after a
  member's first look new and post a duplicate card each cycle.
- **Phase 2 may never happen.** Phase 1 is built as if it is the whole thing,
  because for now it is.

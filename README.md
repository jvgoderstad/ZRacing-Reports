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

    🔥 PB  5m 348 W (was 331 W)

    Beat @sondre by 4s
    ⚠︎ provisional · race 4488123
```

Races only. No live data, no training metrics, no onboarding flow, and no custom
Elo — phase 2 brings vELO, which does rating properly against the whole field.

## How it runs

No hardware, nothing to keep switched on — four free services:

```
GitHub Actions    zracing poll: detect, card, re-check, patch
Supabase          pg_cron starts that poll every hour (db/timer.sql)
Discord webhook   how cards get posted and later patched in place
Vercel            api/interactions.py: the slash commands
                  api/image.py: the card images, drawn on request
Supabase          all state, and the poll timer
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

### 6. Link everyone

Each member runs `/link <zwift-id>` in Discord, or someone with Manage Server
links them with `/link <zwift-id> member:@them`. The poll runs every hour, at :07, started by a timer in
Supabase (`db/timer.sql` — it needs a GitHub token stored in Supabase's vault;
the file says how). To watch one straight away, run **Actions →
poll → Run workflow** and read the log.

To pause polling, disable the workflow in the Actions tab (… → Disable
workflow) rather than editing the schedule.

## Things to know about this setup

- **The timer lives in Supabase, not GitHub.** GitHub's own schedule skipped
  hours of slots on this repository, so a pg_cron job starts the poll at :07
  through the GitHub API instead. GitHub's schedule stays as a 3-hourly safety
  net. A card up to ~65 minutes after ZwiftPower publishes the result is the
  normal worst case. If cards stop, check `net._http_response` in Supabase
  for the last status codes (204 is good; 401 means the token expired).
- **Scheduled workflows switch themselves off after 60 days without a push.**
  Silent, and the failure most likely to bite months from now. Push something,
  or re-enable it in the Actions tab.
- **Minutes.** Every run is billed rounded up to a whole minute. Hourly, plus
  the 3-hourly safety net, is ~960 a month, well inside the 2,000 free on a
  private repo; every 30 minutes came close, and the overrun is silent: the
  poller just stops. A run that creeps past 60 seconds bills 2 minutes, so check
  the duration in the Actions tab after adding members. Anything that retries
  with backoff inside a poll (a refused ZwiftPower page) costs minutes too.
- **Commands must answer within three seconds**, or Discord says "The
  application did not respond". The Vercel functions run in Stockholm (`arn1`
  in vercel.json), next to the Supabase database, so each query takes
  milliseconds, not the ~0.4 s each from the US default; and a pg_cron job
  (`zracing-warm`, db/timer.sql) pings the endpoint every five minutes so a
  command rarely meets a cold start.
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
| `/profile [@member]` | Record, trends, recent races and a category estimate (95% of best 20m against ZwiftPower's W/kg and watts lines) |
| `/form [@member]` | The last 30 days against the rest of the window: W/kg and finishes with rolling averages, and a trend |
| `/style [@member]` | Sprinter, puncheur, pursuiter, climber, TT or all-rounder: each duration ranked against the whole field of every race the rider rode, averaged, the way ZwiftRacing.app names phenotypes |
| `/leaderboard [metric]` | Every member ranked on one number: best 20m/5m/1m/15s W/kg, average W/kg or finish, races, wins, podiums, points |
| `/records [@member]` | Personal bests: best finish, 20m/5m/1m power, race W/kg |
| `/h2h @member` | Head-to-head: scoreline, side-by-side stats, both power curves in W/kg, gap trend and every race you rode together |
| `/standings [series]` | One series' table, or every series and its leader — start typing to pick |
| `/race <race>` | Every member in one race, in finishing order |
| `/recheck <race>` | Queue a re-poll of one of your races for the next cycle |
| `/segments <segment>` | KOM and sprint boards: every member's fastest time on one segment, all time, from races and group rides |
| `/upcoming` | Races members have signed up for over the next few days, with who's riding, as the last poll saw them |
| `/status` | Is the bot polling? When it last ran, what that cycle did, how fresh the style ranks are — only you see it |
| `/help` | What the bot does, and every command — only you see it |

`/standings`, `/race` and `/recheck` suggest matches as you type. Every card's
footer shows its race id, and its title links to the race on ZwiftPower.

## What gets posted

Cards, group cards, the weekly recap and the `/profile`, `/records`, `/h2h`,
`/standings` and `/race` replies are **images**: a dark card with the
event, performance and power panels, a power curve against the rider's best
before, and finish and W/kg trends on the profile. Discord fetches each image
from `api/image.py` on Vercel, which draws it from Supabase on request — nothing
is uploaded or stored. Each image URL carries a hash of what it shows, so a
revised result gets a fresh image and an unchanged one comes from Discord's
cache. With `PUBLIC_URL` empty the bot falls back to text cards.

`/profile`, `/records`, `/h2h` and `/standings` count only the **last 90 days**
of races (`STATS_WINDOW_DAYS`, 0 for everything stored), and each card says so.
Older results stay stored; they just stop counting. Race cards still compare a
result against everything stored when marking PBs.

- **A card per finish**, as soon as ZwiftPower has the result — see below.
- **A group card** when two or more members rode the same race: everyone in
  finishing order, with gaps. Posted when the second result lands and patched
  in place like the member cards.
- **PB** marks on a card when it beats that rider's best power at any point on
  the curve (5s to 20m) or race W/kg from earlier races. Only races the bot has stored count, and power
  ZwiftPower flagged as an anomaly never does.
- **A weekly recap** every Monday (`DIGEST_WEEKDAY`, 0–6, or -1 to turn it off)
  from 07:00 UTC (`DIGEST_HOUR`): races per rider, wins, podiums, PBs, races
  ridden together. Built from stored results; it costs ZwiftPower nothing.
- **Milestones** on a card: 10th, 25th, 50th… race tracked, first recorded win
  or podium, and a first race in a higher pen than ever before (racing up
  again, as in a ZRL team's pen, is not one).
- **Rivalry lines** on a card: "First time ahead of Sondre in 4 races", "3 in a
  row ahead of Erik" — from earlier races the two of you rode together.
- **Monthly awards** on the 1st (`MONTHLY_AWARDS`, on by default) from
  `DIGEST_HOUR`: most races, best finish, biggest W/kg gain on the 60 days
  before, biggest PB in percent, and the rivalry of the month.
- **"Who's in?"** as soon as a member signs up for a race (in Zwift or the
  Companion app): who's riding, when (in each reader's own time zone), the
  route, and a link to sign up. Edited as more members join.
- **A race preview** in the last hour before the start (`PREVIEW_HOURS`, 0 turns both
  off), an image like the other cards: for each members' category, everyone
  signed up as a dot on a 20-minute W/kg line (ZwiftPower's 90-day best), with
  the median and top-10 average, and each member's rank in it; then the group's
  best times on the route's KOMs and sprints, from earlier races on it. The
  start time stays text above the image, in each reader's own time zone. A race first seen
  inside that hour gets the preview only.

  ZwiftPower lists some 500 races over the next three days, too many to read
  every sign-up list each poll. The bot reads the lists of races in a series a
  member raced in the last 60 days (ZRL, a league, a weekly race: the same
  title with other numbers), up to 15 per poll. A series with only a few races
  in the list is read days ahead; one that runs every hour (a tour stage) only
  within 2 hours of each start, so it gets a preview but rarely a nudge. A
  one-off race in no such series goes unseen. `zracing doctor` lists the races it would
  read.

  The bot's Zwift account also follows every member (`ZWIFT_FOLLOW`, on by
  default), using the ZwiftPower login, which is a Zwift login. Zwift counts,
  per event, the followed riders signed up; ZwiftPower's own "friends" count
  turned out not to follow those follows, so for now `zracing doctor
  --event-search` uses Zwift's counts to explain a missed sign-up. A member
  whose profile asks to approve followers accepts the request once in the
  Companion app. Zwift's API is unofficial and can break without notice.

## Result revision

ZwiftPower results are provisional at first. Category enforcement, missing heart
rate, power anomalies and ZADA reviews land hours after the finish, and
positions shift as riders above get removed.

The card is posted as soon as the result appears, marked provisional, and
re-checked at +2h, +8h and +24h. **On change the existing message is patched —
never a second card for the same race.** A member who was in the field and is no
longer in it is read as a DQ, and the card says so. Results go final at 24h, or
as soon as a DQ has held through a second check.

## Series

ZwiftPower has no idea which races belong together, so the bot works it out
from the event name: it cuts off the round number, the division or category and
the start time, and races with what is left in common form a series.

```
NCF eCUP 26/27 - Sesong 1 - Runde 1 - Sc - H     ->  NCF eCUP 26/27 - Sesong 1
Zwift Racing League 26/27: Fast & Fresh : Open…  ->  Zwift Racing League 26/27: Fast & Fresh
Tour de Zwift Stage 3: Watopia                   ->  Tour de Zwift
PACK 1.5 Weekly Wind Down                        ->  PACK 1.5 Weekly Wind Down
```

A recurring weekly race is its own series. Tables rank on ZwiftPower points,
ties going to the better best finish. The rules are heuristics in
`src/zracing/series.py`, each with a test beside it, so a series it splits or
merges wrongly is a one-line fix.

## Coverage, and what this cannot see

- Members need a ZwiftPower account with their Zwift account linked. No
  ZwiftPower registration, no card.
- Some events never appear on ZwiftPower at all. Those races cannot be reported
  by anything in phase 1.
- A race first appears with provisional positions. Expect the card to move.
- Races older than `BACKFILL_WINDOW_HOURS` (48 by default) are never carded, so
  linking a new member does not dump their history into the channel.
- Instead, a newly linked member's last `HISTORY_DAYS` (90) of races are
  **imported silently** on their first poll: stored as final, no cards, so
  `/profile`, `/records`, `/standings` and PB comparisons have something to work
  with from day one. One ZwiftPower request per race, once; that first poll
  takes longer than a minute and bills accordingly. Set `HISTORY_DAYS=0` to
  skip it.
- **Every past race** can be stored with the **import history** workflow
  (Actions → import history → Run workflow; `days` 0 is everything on
  ZwiftPower). No cards are posted. It is one ZwiftPower request per race, so a
  long history takes a while; it stops cleanly before its 3-hour limit and a
  second run continues where it left off. The full history feeds PBs,
  milestones and rivalries; the history cards still count the last 90 days.
- **Race cards compare with the category**: what the Cat winner and top ten
  rode for 20 minutes beside the member's own number, and a line when one of
  the member's durations ranked near the top of the category that day ("Best 5s
  in Cat C"). Both come from the stored field, at no extra request.
- **Race type and category labels** appear only where they tell you something:
  group rides, time trials, team time trials and crits are labelled on race
  cards, group cards and `/profile` (ZwiftPower's format tags, plus the event
  name for crits and TTTs; a plain race gets no label). A placing carries its
  category when the placings beside it came from different categories, on the
  weekly recap, monthly awards, `/standings`, `/records`, `/profile` and `/h2h`.
- **KOMs and sprints** come from ZwiftPower's segment results: every rider's
  time on every segment of an event, races and group rides alike. The poller
  keeps the members' times (`segment_efforts`) and each segment's name once
  (`segments`), as a KOM, a sprint or a plain segment by its name or, failing
  that, zwift-data's segment list (MIT); `/segments` shows the all-time board and race cards say when a
  member set a new group KOM or sprint record, a top-three time or a PB. For
  events stored before this, run **import history** with `what` set to
  `segments` (`days` 0 for all).
- **Group rides count for nothing.** ZwiftPower logs them alongside races; they
  are stored and stay in `/profile`'s race list, labelled, but get no card and
  no stat counts them: race totals, wins, PBs, standings, the recap and awards,
  head-to-head, form, the leaderboard, milestones, rivalries and style.
- **Routes** come from the route id on the rider's ZwiftPower race log, named
  through a bundled table from [zwift-data](https://github.com/andipaetzold/zwift-data)
  (MIT). Each poll fills in stored races that have none.
- **`/style` ranks riders against the whole field of each race**, not only
  the members: ZwiftPower's result page for a race carries every finisher's
  power curve, and the poller keeps those rows (`field_powers`) for each new
  race. For races stored before that, run **import history** with `what` set
  to `field` (and `days` 90). The poller averages each member's percentile per
  duration over the last 90 days, so a reply reads one small row.
- Results stored before a new field existed (the full power curve, heart rate
  and weight came with the image cards) can be filled in by running the **poll**
  workflow by hand with `refresh_days` set, e.g. 90. It re-reads those races
  from ZwiftPower — one request per race, no cards posted or changed.

If two cycles in a row fail for everybody, the poller posts to the alerts
channel rather than failing silently — the failure mode that otherwise looks
exactly like a quiet week. It says once, and says again when it recovers.

## How it fits together

| Module | Does |
|---|---|
| `zracing/app.py` | the `zracing` command: `doctor`, `register`, `poll`, `refresh`, `dry-run` |
| `zracing/doctor.py` | the setup check |
| `zracing/discord_app.py` | slash command definitions, registration |
| `zracing/providers/base.py` | `ResultsProvider` — the phase boundary |
| `zracing/providers/zwiftpower.py` | phase 1's provider: politeness, caching, backoff |
| `zracing/providers/mapping.py` | ZwiftPower's JSON in our shapes, pure and tested |
| `zracing/poller.py` | one cycle, and the silent-failure watchdog |
| `zracing/revision.py` | the +2h/+8h/+24h re-check schedule and PATCH decision |
| `zracing/series.py` | which races form a series, from the event name |
| `zracing/digest.py` | the Monday recap |
| `zracing/ratings/` | series tables, profile, head-to-head, personal bests |
| `zracing/bot/cards.py` | member, group and recap cards, rendered without Discord |
| `zracing/render/` | the image cards: drawing primitives, designs, and the URL scheme |
| `zracing/bot/webhook.py` | posting and patching cards |
| `zracing/bot/handlers.py` | the slash commands |
| `zracing/interactions.py` | Discord HTTP interactions: verify, dispatch |
| `zracing/storage/` | Supabase in production, in-memory for tests and `dry-run` |
| `zracing/keyring_env.py` | lets `zpdatafetch` read credentials from the environment |
| `api/interactions.py` | the Vercel function for slash commands |
| `api/image.py` | the Vercel function that draws card images |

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

# ZRacing Reports — original brief

> The design brief the project was built from, kept for its reasoning. Where it
> describes the runtime (an always-on Docker container, APScheduler, discord.py)
> it is superseded: the bot runs on GitHub Actions, Vercel and a Discord
> webhook. Clean and seasons were built and later removed; standings are per
> race series instead. See the README.

A Discord bot for a small private group. When a member finishes a Zwift race, the bot posts a report card with their result. iRacing-style, five mates instead of fifty thousand.

## Goal

Racing on Zwift is invisible to everyone but the rider. You finish, you close the app, nobody knows. ZRacing Reports turns each race into a shared event in the group's Discord: a card lands, standings move, someone reacts with an emoji. That loop is the entire product.

## Non-goals

- No live data, no overlays, no in-game anything. Post-race only.
- Not a training tool. No TSS, no CTL, no coaching.
- Not public. Single guild, hand-linked members, no onboarding flow.
- No general ride tracking. **Races only.** A card for every Sunday spin devalues the card.
- No custom Elo, ever. Phase 2 brings vELO, which does this properly against the whole field. Do not build a throwaway rating in the meantime.

## Two phases

**ZwiftRacing.app API access is not available yet.** Tim Hanson is mid-migration, reclassifying 55 existing API users into Organizer / Club / Hobby tiers, and new keys aren't being issued. We've registered interest. It may be weeks, it may not happen.

So the build is staged:

| | Source | Status |
|---|---|---|
| **Phase 1** | ZwiftPower only | Build now |
| **Phase 2** | Add ZwiftRacing vELO | When the key arrives |

Phase 1 is a complete, useful product on its own. Phase 2 adds a rating line to the card and a better standings table. **Nothing in phase 1 gets thrown away** if the key never comes, and nothing needs restructuring when it does. That constraint drives the `ResultsProvider` interface below, which is the single most important structural decision in this brief.

## Data layer

Everything goes through **`zpdatafetch`** (https://github.com/puckdoug/zpdatafetch, MIT, Python 3.10+). One dependency, both sources, already implemented. No scraping code in this repo.

```
pip install zpdatafetch
```

**Phase 1** uses `zpdatafetch` — `Cyclist` (rider results and rankings) and `Result` (per-race finish, points, power, flags).

**Phase 2** adds `zrdatafetch` — `ZRRider` (vELO rating, rank, max30/max90) and `ZRResult` (race results with rating changes).

### The provider interface

Define this before writing any fetching code:

```python
class ResultsProvider(Protocol):
    def poll_members(self, members: list[Member]) -> list[RaceDetection]: ...
    def fetch_result(self, race_id: str, member: Member) -> RaceResult: ...
```

`ZwiftPowerProvider` implements it in phase 1. `ZwiftRacingProvider` joins it in phase 2 as a *supplementary* rating source, not a replacement — ZwiftPower keeps supplying flags and power regardless, because ZwiftRacing doesn't carry them. The rating and Discord layers only ever see `RaceResult`, so neither changes between phases.

### Credentials

- **ZwiftPower (phase 1):** account username and password. **Use a separate account from the one you ride and race on**, per the library maintainer's own advice.
- **ZwiftRacing (phase 2):** an authorization header value, issued by Tim Hanson when applications reopen.

The library reads credentials from the system keyring by default. Alternate keyring backends are an untested open TODO in the project, so verify a shim works in a container before building on top. `keyrings.alt` with an env-backed backend is the least invasive route.

## Runtime

A single always-on Docker container. Not serverless — the keyring dependency and the persistent scheduler both fight it, and there's no reason to.

```
Docker container
  ├─ discord.py          gateway connection, slash commands
  ├─ APScheduler         20-minute poll cycle
  ├─ zpdatafetch         data layer
  └─ Supabase (Postgres) state
```

Supabase over SQLite so state survives container rebuilds and you can inspect it from the browser.

## Data model

```
members        discord_id, zwift_id, display_name, linked_at
seasons        id, name, starts_at, ends_at
races          zwift_event_id, name, route, distance_km, started_at, category
results        id, member_id, race_id, position_cat, position_overall,
               finish_time_s, gap_to_winner_s, avg_power, wkg, np,
               peak_20m, peak_5m, peak_1m, zp_points,
               velo_before, velo_after, velo_delta, velo_rated,
               flags[], status, is_final,
               discord_message_id, posted_at, last_checked_at
ratings        member_id, season_id, clean, races_count,
               velo, velo_rank
```

The `velo_*` columns ship nullable in phase 1 and stay empty until the key arrives. Cheaper than a migration later.

`status` is `provisional | final | dq | flagged`. `is_final` gates whether the poller keeps re-checking.

## Poll cycle

**Phase 1**, every 20 minutes: fetch each member's `Cyclist` record, diff against stored results, and for anything new pull the full `Result` for that event. Five members means five light requests per cycle. ZwiftPower publishes no rate limits, which is not permission — cache, back off on any non-200, never parallelise bursts. It's a free service.

**Phase 2** inserts a cheaper primary detector in front: one batch `ZRRider` call catches rated races immediately and costs a single request. The ZwiftPower path stays as the fallback, and it must, because **not every event feeds vELO** — riders report getting points from some events and not others, and ZRL races are excluded entirely. Drop the ZwiftPower path and those races silently never get a card.

## Result revision handling

The single most important behaviour in this bot, and the easiest to get wrong.

ZwiftPower results are provisional at first. Category enforcement, missing heart rate, power anomalies and ZADA reviews all land hours after the finish, and positions shift as riders above get removed.

- Post the card as soon as the result appears, marked provisional in the footer.
- Re-check at +2h, +8h, and +24h. Mark final at 24h or when flags settle.
- On change, **PATCH the existing Discord message.** Never post a second card for the same race.
- On a DQ, edit the card and say so plainly. A visible DQ is funnier than a vanished one.

A card that quietly updates from P4 to P3 is charming. Three cards for one race is spam.

## Ratings

**Clean** is yours, works from day one, and nothing else provides it. The Safety Rating analogue. Starts at 5.00, rises slowly for finishes with no ZwiftPower flags, drops sharply for DQs and power anomalies. Lets a disciplined rider outrank a stronger sloppy one, which is the tension that makes SR interesting in iRacing.

*Open question: exempt missing-HR flags? A dead strap isn't a moral failing.*

**Phase 1 standings** rank on ZwiftPower points accumulated within the season. Real data, no invented maths, and it disappears cleanly when vELO arrives.

**Phase 2 adds vELO** straight from ZwiftRacing — report the delta, compute nothing. Where a race is unrated, the card reads `unrated` in place of a delta. Season standings switch to vELO gained within the season, so late starters aren't buried. Historical rating lookups at an arbitrary timestamp mean seasons can be backfilled rather than starting empty.

**Seasons** run six weeks. Nothing resets: vELO is ZwiftRacing's number, not yours, and Clean is slow-moving by design.

## Discord surface

**The card** (rich embed, auto-posted). Phase 1:

```
🏁  ZHR Morning Race — Watopia Figure 8
    Cat B · 34.2 km · 19 Aug

    P4 / 41                        +18 pts
    +0:12 to winner

    268 W · 3.6 W/kg · NP 281
    20m 291 W  ·  5m 348 W  ·  1m 512 W

    Beat @sondre by 4s  ·  Season: 3rd, 11 races
    ⚠︎ provisional
```

Phase 2 swaps the points figure for `vELO ▲ +18 → 1547`. Same layout, one field.

**Commands:**

| Command | Does |
|---|---|
| `/link <zwift-id>` | Map Discord user to Zwift rider |
| `/profile [@member]` | Season record, Clean, last 5 races |
| `/h2h @member` | Head-to-head record |
| `/standings` | Season table |
| `/season` | Current season status, days remaining |
| `/recheck <race>` | Force a re-poll |

Readable on a phone. Two power lines maximum; everything else behind `/profile`.

## Build order

**Phase 1:**

1. **Prove the data layer.** A standalone script that fetches one rider from ZwiftPower and prints JSON. Confirms credentials, the keyring shim in a container, and that login actually works. Nothing else starts until this is boring.
2. **Provider interface.** Define `ResultsProvider` and `RaceResult` first, then implement `ZwiftPowerProvider` behind it. Resist the urge to skip this because there's only one provider today — it's the whole reason phase 2 is cheap.
3. **Schema + `/link`.** Supabase tables, Discord app registered, linking works end to end.
4. **Poller, plain cards.** Run it for a week of real races. Confirm no duplicates and no misses.
5. **Revision logic.** Re-check schedule, message editing, provisional and final states. Test against a race that actually gets a DQ.
6. **Clean, seasons, standings.** Then polish: head-to-head lines, PB flags, season summary card.

**Phase 2, when the key arrives:**

7. `ZwiftRacingProvider` behind the same interface, batch detection in front of the ZwiftPower path, vELO on the card, standings switched over, history backfilled.

Steps 1 through 4 are the project. Everything after is decoration, in the good sense.

## Risks

- **Phase 2 may never happen.** New API access is closed and the tiering work is ongoing. Build phase 1 as if it's the whole thing, because for now it is.
- **ZwiftPower fragility.** The library's own maintainer notes ZwiftRacing has a clean documented API and ZwiftPower does not. That side will break occasionally. It's someone else's code to fix now, but pin the version and watch the repo.
- **Small maintainer.** One person, a handful of stars. MIT licensed, so fork it if it goes quiet.
- **Coverage.** Members need ZwiftPower registration with their Zwift account linked. Some races won't appear anywhere. Set expectations in the README rather than debugging phantom missing races.
- **Platform direction.** Zwift keeps pulling results onto its own surfaces. The provider interface is the hedge — a third implementation should cost a day, not a rewrite.
- **Silent failure is the default failure mode.** If the poller returns nothing for all members two cycles running, post to a private channel.

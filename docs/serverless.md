# Running with no hardware at all

Three free services, nothing to keep switched on:

```
Supabase          state
GitHub Actions    the scheduler — one poll cycle every 20 minutes
Vercel            the six slash commands, as an HTTPS endpoint
Discord webhook   how cards get posted and patched
```

Same poller, same revision logic, same cards as the container deployment. Only
the scheduler and the transport differ, which is what the `Publisher` protocol
and the `ResultsProvider` interface were for.

## What you give up

Be clear-eyed about this before setting it up.

- **The 20-minute interval becomes a floor, not a promise.** GitHub's scheduled
  workflows are best-effort and drift 5–20 minutes when the platform is busy. A
  race card arriving 35 minutes after the finish instead of 20 is the normal
  worst case. For a post-race report card that is fine; if it ever isn't, the
  container deployment is exact.
- **Scheduled workflows switch themselves off after 60 days without repository
  activity.** Push something, or re-enable it in the Actions tab. This is the
  failure mode most likely to bite you months from now, and it is silent.
- **Actions minutes are only free without limit on public repositories.** A
  20-minute cadence is ~2,160 runs a month, billed per minute rounded up, which
  overruns the 2,000-minute free allowance for private repos — and the overrun
  is silent: the poller simply stops. Either make the repository public (there
  are no secrets in it; everything comes from environment variables and
  encrypted secrets, neither of which live in the tree), or widen the cron to
  `*/30`, which fits inside the allowance with room to spare.
- **`/recheck` becomes asynchronous.** With no process standing by, it marks the
  result and the next cycle does the fetch. The command says so rather than
  pretending otherwise.

## 1. Supabase

Already done for this deployment:

| | |
|---|---|
| Project | `ZRacing-Reports` (`dfnutktacqhygwbmhyst`), eu-north-1 |
| `SUPABASE_URL` | `https://dfnutktacqhygwbmhyst.supabase.co` |
| Schema | applied, including `recheck_requested` |
| Season 1 | seeded, running six weeks from 20 Aug |
| RLS | enabled on all five tables, no policies |

`SUPABASE_KEY` is the **service role** key, from Project Settings → API Keys.
It is not retrievable through the management API by design, so it has to be
copied from the dashboard once.

That RLS line matters. The bot uses the service role key, which bypasses RLS
entirely. The publishable key is meant to be handed out, and with RLS off it
would give anyone holding it read and write on every table. Enabled with no
policies, the publishable key can reach nothing — which is right for a service
with no browser clients.

For a fresh project instead: run `db/schema.sql` and seed a season.

## 2. Discord

In the developer portal, create the application and bot as normal, then collect:

- **Application ID** and **Public Key** — General Information
- **Bot token** — Bot → Reset Token

Invite the bot with scopes `bot` + `applications.commands`.

In the results channel: Edit Channel → Integrations → Webhooks → New Webhook →
Copy Webhook URL. Do the same for a private alerts channel. These are the
`RESULTS_WEBHOOK_URL` and `ALERTS_WEBHOOK_URL`.

A webhook URL is a bearer credential — anyone holding it can post to that
channel. Treat it like a password.

## 3. The commands endpoint on Vercel

Import the repository at [vercel.com/new](https://vercel.com/new). No build
configuration needed; `vercel.json` points at `api/interactions.py`.

Set these environment variables in the Vercel project:

| Variable | Value |
|---|---|
| `DISCORD_PUBLIC_KEY` | from the developer portal |
| `SUPABASE_URL` | your project URL |
| `SUPABASE_KEY` | service role key |

Deploy, then set **Interactions Endpoint URL** in the developer portal to:

```
https://<your-deployment>.vercel.app/api/interactions
```

Discord validates the endpoint by sending a deliberately invalid signature and
expecting a 401. If saving fails, the signature verification is the thing to
look at — not the command logic.

Finally, register the commands (they exist in code, but Discord needs telling).
Add `DISCORD_APP_ID`, `DISCORD_BOT_TOKEN` and `DISCORD_GUILD_ID` to the
repository secrets alongside the others, then run **Actions →
register-commands → Run workflow**. No local Python needed.

Run it again whenever a command's name, description or options change.

## 4. The poller on GitHub Actions

Repository → Settings → Secrets and variables → Actions → New repository secret,
six of them:

```
ZWIFTPOWER_USERNAME
ZWIFTPOWER_PASSWORD
SUPABASE_URL
SUPABASE_KEY
RESULTS_WEBHOOK_URL
ALERTS_WEBHOOK_URL
```

Then run `.github/workflows/poll.yml` once by hand — Actions → poll → Run
workflow — and read the log. That first manual run is the equivalent of the
`prove_data_layer.py` step: it tells you whether ZwiftPower login works from a
runner, whether Supabase accepts writes, and whether the webhook posts.

### Last step: turn the schedule on

`poll.yml` ships with its `schedule:` trigger commented out. Once the manual run
comes back green, uncomment these two lines and push:

```yaml
on:
  schedule:
    - cron: "*/20 * * * *"
  workflow_dispatch:
```

It is off by default because Actions bills **per minute, rounded up**. An
unconfigured repo firing every 20 minutes spends a full minute per no-op run —
about 2,160 minutes a month, which is the entire free private-repo allowance,
for nothing.

Which brings up the arithmetic you need to settle before turning it on.

## Watching it

- **Actions tab** — every cycle is a run, with full logs. Better history than
  `docker logs` gives you.
- **The alerts channel** — the watchdog posts there after two dead cycles, same
  as in the container deployment.
- A cycle that errors is logged and alerted but does **not** fail the workflow
  run. A red X on every transient ZwiftPower hiccup would train you to ignore
  the Actions tab, which is where the real failures show up.

## Moving off it later

All state is in Supabase, so switching to the always-on container is mostly
configuration: deploy it with `DISCORD_TOKEN` set, disable `poll.yml`, and clear
the interactions endpoint URL in the developer portal.

One real catch. **A bot can only edit messages it wrote.** Cards posted by the
webhook are authored by the webhook, so after migrating, the gateway bot cannot
patch them — any card still inside its 24-hour revision window stops updating,
and the edit fails silently into the log. Cards already final are unaffected,
since nothing was going to touch them again.

Two ways round it, both fine:

- Migrate during a quiet stretch — no races in the previous 24 hours means
  nothing in flight to lose.
- Or keep the webhook as the transport in the container deployment too: set
  `RESULTS_WEBHOOK_URL` and use `WebhookPublisher` there, so authorship never
  changes and only the scheduler moves. The gateway is then doing nothing but
  serving slash commands.

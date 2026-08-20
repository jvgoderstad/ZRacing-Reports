# Running on a Synology NAS

The bot is a good fit for a NAS: it dials out only (no ports to forward), keeps
no state on disk (Supabase holds it), and mounts no volumes, so the usual
Synology permission fights don't happen. `restart: unless-stopped` brings it
back after a reboot or a DSM update.

Two things decide how much work this is.

## 1. Can the model run containers?

Package Center → search "Container Manager". If it's there, skip to
[Deploying](#deploying).

If it isn't, your model is one Synology excludes. The 64-bit ARM models —
**DS118, DS218, DS218play, DS418, DS418j, DS119j, RS819** — are excluded
despite sharing a CPU (Realtek RTD1296) with the DS220j and DS120j, which are
supported. It is a product-line decision, not a technical limit.

[007revad/ContainerManager_for_all_armv8](https://github.com/007revad/ContainerManager_for_all_armv8)
installs it on exactly those models. Requires DSM 7.2 or later; confirmed
through DSM 7.3.

After installing, go to Package Center → Settings → Auto-update and make sure
**"All Packages" is not ticked**, or Synology will overwrite it on the next
update round.

This is an unsupported modification to the machine holding your data. It is a
package install rather than anything near the bootloader, and the author is
well regarded, but it is your call. A £5/month VPS or any spare Raspberry Pi
runs this identically, and because all state lives in Supabase, moving hosts
later costs one `docker compose up -d` and nothing else.

## 2. Can it build the image?

Probably not, and it doesn't need to.

| NAS | Build locally? |
|---|---|
| x86_64 (Plus/Value models) | Yes, a couple of minutes |
| aarch64 with ≥2GB RAM | Yes, slowly |
| aarch64 with 1GB RAM (DS218play, DS118, DS218…) | Don't. Pull instead. |

`docker-compose.ghcr.yml` runs a pre-built multi-arch image from GHCR, built by
`.github/workflows/image.yml` on every push. The NAS downloads about 150MB and
compiles nothing.

## Deploying

Enable SSH: Control Panel → Terminal & SNMP → Enable SSH service.

```sh
ssh you@your-nas
sudo -i
mkdir -p /volume1/docker/zracing && cd /volume1/docker/zracing
```

Put three files here — `docker-compose.ghcr.yml`, `.env`, and (for the first
run) nothing else. Either clone the repo if `git` is available, or copy the two
files over with File Station. Remember File Station hides dotfiles by default:
View → Show hidden files, or create `.env` over SSH.

```sh
cp .env.example .env
vi .env                                          # fill in every value
```

The repository is private, so the image is too. Authenticate once — GitHub →
Settings → Developer settings → Personal access tokens → classic, with the
`read:packages` scope, then:

```sh
echo 'ghp_yourtoken' | docker login ghcr.io -u jvgoderstad --password-stdin
docker compose -f docker-compose.ghcr.yml pull
```

The login persists in `/root/.docker/config.json`, so this is a one-time step.
(Making the GHCR package public instead removes the need for it — Packages →
zracing-reports → Package settings → Change visibility. The image contains no
secrets; everything comes from `.env` at runtime.)

Prove the data layer before starting anything long-running:

```sh
docker compose -f docker-compose.ghcr.yml run --rm bot \
  python scripts/prove_data_layer.py <your-zwift-id>
```

Four `OK` lines and a list of your recent races means the hard part is done.
Then:

```sh
docker compose -f docker-compose.ghcr.yml up -d
docker compose -f docker-compose.ghcr.yml logs -f
```

## Once it's running

Container Manager's UI will show the container and let you stop and start it,
even though it was created over SSH. The log viewer there is worse than
`docker compose logs -f`; use SSH when something is actually wrong.

To update:

```sh
cd /volume1/docker/zracing
docker compose -f docker-compose.ghcr.yml pull
docker compose -f docker-compose.ghcr.yml up -d
```

## Things that will bite

**The clock.** The re-check schedule (+2h/+8h/+24h) and season windows run on
wall-clock time. Control Panel → Regional Options → Time → make sure NTP is on.
Timezone doesn't matter — everything internally is UTC.

**Memory.** The bot idles around 150MB. On a 1GB NAS that's fine next to DSM,
but don't also run Plex transcoding and expect a good time.

**DSM updates.** The container comes back on its own. If you used the ARM
workaround, check after a major DSM version jump that Container Manager
survived — and keep that auto-update box unticked.

**Don't add a volume.** There's nothing to persist. Mounting a Synology share
into a container running as uid 10001 is the exact fight this setup avoids.

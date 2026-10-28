-- ZRacing Reports — Supabase (Postgres) schema.
--
-- Paste into Supabase → SQL Editor → Run. Idempotent: safe to re-run after an
-- upgrade, and that is how new tables arrive. `zracing doctor` says when it is
-- needed.
--
-- The velo_* columns ship nullable in phase 1 and stay empty until a
-- ZwiftRacing key exists. Cheaper than a migration later.
--
-- Series are not stored: they are read off event names (src/zracing/series.py).
--
-- The poll timer (pg_cron starting the GitHub workflow) is separate, in
-- db/timer.sql, because it needs a token stored in the vault first.

create table if not exists members (
  id            bigserial primary key,
  discord_id    bigint      not null unique,
  zwift_id      bigint      not null unique,
  display_name  text        not null,
  linked_at     timestamptz not null default now()
);

create table if not exists races (
  id              bigserial primary key,
  zwift_event_id  text        not null unique,
  name            text        not null default '',
  route           text,
  distance_km     numeric,
  race_type       text,  -- 'Group ride', 'Time trial', 'Crit'…; '' for a race
  started_at      timestamptz,
  category        text        not null default ''
);

create table if not exists results (
  id                 bigserial primary key,
  member_id          bigint      not null references members(id) on delete cascade,
  race_id            bigint      not null references races(id)   on delete cascade,

  category           text,  -- the pen this member rode; races.category is one member's
  position_cat       integer,
  position_overall   integer,
  field_size_cat     integer,
  field_size_overall integer,
  finish_time_s      numeric,
  gap_to_winner_s    numeric,

  avg_power          integer,
  wkg                numeric,
  np                 integer,
  peak_20m           integer,
  peak_5m            integer,
  peak_1m            integer,
  peak_5s            integer,
  peak_15s           integer,
  peak_30s           integer,
  peak_2m            integer,
  avg_hr             integer,
  max_hr             integer,
  weight_kg          numeric,

  zp_points          numeric,
  velo_before        numeric,
  velo_after         numeric,
  velo_delta         numeric,
  velo_rated         boolean,

  flags              text[]      not null default '{}',
  extra_flags        text[]      not null default '{}',
  status             text        not null default 'provisional'
                     check (status in ('provisional', 'final', 'dq', 'flagged')),
  is_final           boolean     not null default false,

  discord_message_id bigint,
  posted_at          timestamptz,
  last_checked_at    timestamptz,
  recheck_count      integer     not null default 0,
  -- Set by /recheck; the next poll cycle acts on it and clears it.
  recheck_requested  boolean     not null default false,

  unique (member_id, race_id)
);

-- The history cards ask for the last 90 days of races.
create index if not exists races_started_idx on races (started_at);
-- Every race lookup and join goes through results.race_id; the unique key on
-- (member_id, race_id) only helps queries that start from the member.
create index if not exists results_race_idx on results (race_id);
-- The poller's hot query: everything still being re-checked.
create index if not exists results_open_idx on results (is_final, last_checked_at)
  where is_final = false;
create index if not exists results_requested_idx on results (recheck_requested)
  where recheck_requested;

-- Added after the first release; create table above already has them, these
-- bring an older project up to date. Safe to re-run.
alter table results add column if not exists peak_5s   integer;
alter table results add column if not exists peak_15s  integer;
alter table results add column if not exists peak_30s  integer;
alter table results add column if not exists peak_2m   integer;
alter table results add column if not exists avg_hr    integer;
alter table results add column if not exists max_hr    integer;
alter table results add column if not exists weight_kg numeric;
alter table races   add column if not exists race_type text;
alter table results add column if not exists category  text;

-- Everyone's power curve in the members' races, members or not: the population
-- /style ranks a rider against. Keyed by ZwiftPower's own ids; no link to the
-- tables above, since almost nobody here is a member.
create table if not exists field_powers (
  race_id     text        not null,  -- zwift_event_id
  zwift_id    bigint      not null,
  started_at  timestamptz,
  weight_kg   numeric     not null,
  peak_5s     integer,
  peak_15s    integer,
  peak_30s    integer,
  peak_1m     integer,
  peak_2m     integer,
  peak_5m     integer,
  peak_20m    integer,
  category    text,  -- '' when the race had none; null on rows from before
  position    integer,  -- finishing place in the category
  primary key (race_id, zwift_id)
);
create index if not exists field_powers_started_idx on field_powers (started_at);
alter table field_powers add column if not exists category text;
alter table field_powers add column if not exists position integer;

-- KOMs and sprints. ZwiftPower times every rider on every segment of an event;
-- the members' times are kept here, races and group rides alike, and the
-- segments' names once each (a segment id is the same in every event).
create table if not exists segments (
  id    integer primary key,  -- ZwiftPower's sprint id
  name  text    not null,
  kind  text    not null default ''  -- 'KOM', 'Sprint' or ''
);
create table if not exists segment_efforts (
  race_id      text        not null,  -- zwift_event_id
  zwift_id     bigint      not null,
  segment_id   integer     not null,
  seconds      numeric     not null,
  watts        integer,
  wkg          numeric,
  started_at   timestamptz,
  event_title  text        not null default '',
  primary key (race_id, zwift_id, segment_id)
);
create index if not exists segment_efforts_segment_idx on segment_efforts (segment_id);

-- Poller bookkeeping that must survive between runs. Each poll cycle is a
-- fresh process on GitHub Actions; the watchdog's dead-cycle count, each group
-- card's message id and the last weekly recap live here.
create table if not exists poller_state (
  key         text        primary key,
  value       jsonb       not null default '{}',
  updated_at  timestamptz not null default now()
);

-- Row-level security.
--
-- The bot connects with the service role key, which bypasses RLS entirely. The
-- publishable ("anon") key is designed to be handed out, and with RLS off it
-- would grant the whole internet read and write on every table here. Enabling
-- RLS and defining no policies is the correct posture for a service that has no
-- browser clients: the anon key can reach nothing at all.
--
-- If a web standings page ever wants read access, add a select-only policy for
-- the anon role on the specific tables — never a blanket one.
alter table members      enable row level security;
alter table races        enable row level security;
alter table results      enable row level security;
alter table poller_state enable row level security;
alter table field_powers enable row level security;
alter table segments     enable row level security;
alter table segment_efforts enable row level security;

-- Retired tables, from when the bot had seasons and a Clean rating. Nothing
-- reads them; uncomment to tidy up an older project.
-- drop table if exists ratings;
-- drop table if exists seasons;

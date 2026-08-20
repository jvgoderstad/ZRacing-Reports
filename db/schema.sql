-- ZRacing Reports — Supabase (Postgres) schema.
--
-- The velo_* columns ship nullable in phase 1 and stay empty until a
-- ZwiftRacing key exists. Cheaper than a migration later.

create table if not exists members (
  id            bigserial primary key,
  discord_id    bigint      not null unique,
  zwift_id      bigint      not null unique,
  display_name  text        not null,
  linked_at     timestamptz not null default now()
);

create table if not exists seasons (
  id         bigserial primary key,
  name       text        not null,
  starts_at  timestamptz not null,
  ends_at    timestamptz not null
);

create table if not exists races (
  id              bigserial primary key,
  zwift_event_id  text        not null unique,
  name            text        not null default '',
  route           text,
  distance_km     numeric,
  started_at      timestamptz,
  category        text        not null default ''
);

create table if not exists results (
  id                 bigserial primary key,
  member_id          bigint      not null references members(id) on delete cascade,
  race_id            bigint      not null references races(id)   on delete cascade,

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

-- The poller's hot query: everything still being re-checked.
create index if not exists results_open_idx on results (is_final, last_checked_at)
  where is_final = false;
create index if not exists results_requested_idx on results (recheck_requested)
  where recheck_requested;

create table if not exists ratings (
  member_id   bigint  not null references members(id) on delete cascade,
  season_id   bigint  not null references seasons(id) on delete cascade,
  clean       numeric not null default 5.0,
  races_count integer not null default 0,
  zp_points   numeric not null default 0,
  velo        numeric,
  velo_rank   integer,
  primary key (member_id, season_id)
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
alter table members enable row level security;
alter table seasons enable row level security;
alter table races   enable row level security;
alter table results enable row level security;
alter table ratings enable row level security;

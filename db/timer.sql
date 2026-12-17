-- The poll timer: Supabase starts the GitHub poll workflow every hour, at :07.
--
-- GitHub's own schedule skips slots for hours at a time on a quiet repository.
-- pg_cron here is on time, and pg_net makes the API call. Run this once in the
-- SQL editor (it is already applied on the live project), then store the token:
--
--   select vault.create_secret('<token>', 'github_dispatch_token',
--                              'Starts the poll workflow in ZRacing-Reports');
--
-- The token: GitHub → Settings → Developer settings → Fine-grained tokens,
-- only this repository, permission "Actions: Read and write", nothing else.
-- Until it is stored the timer runs and does nothing.
--
-- To rotate it: select vault.update_secret(id, '<new token>') using the id from
-- vault.secrets where name = 'github_dispatch_token'.
-- Responses land in net._http_response; 204 means the workflow was started.

create extension if not exists pg_cron;
create extension if not exists pg_net;

-- Not exposed through the API: only the database itself (pg_cron) calls this.
create schema if not exists private;
revoke all on schema private from public, anon, authenticated;

create or replace function private.dispatch_poll()
returns bigint
language plpgsql
security definer
set search_path = ''
as $$
declare
  token text;
begin
  select decrypted_secret into token
  from vault.decrypted_secrets
  where name = 'github_dispatch_token'
  limit 1;
  if token is null then
    raise notice 'github_dispatch_token not in the vault yet; nothing dispatched';
    return null;
  end if;
  return net.http_post(
    url := 'https://api.github.com/repos/jvgoderstad/ZRacing-Reports/actions/workflows/poll.yml/dispatches',
    headers := jsonb_build_object(
      'Authorization', 'Bearer ' || token,
      'Accept', 'application/vnd.github+json',
      'X-GitHub-Api-Version', '2022-11-28',
      'User-Agent', 'zracing-reports-timer',
      'Content-Type', 'application/json'
    ),
    body := jsonb_build_object('ref', 'claude/new-session-o29sq1'),
    timeout_milliseconds := 10000
  );
end;
$$;

revoke all on function private.dispatch_poll() from public, anon, authenticated;

-- Hourly, not every 30 minutes: Actions minutes on a private repo are 2,000 a
-- month, and half-hourly runs came close.
select cron.schedule('zracing-poll', '7 * * * *', 'select private.dispatch_poll()');

-- Keeping the slash commands warm. Discord gives a command three seconds; a
-- cold Vercel function spends most of that starting up. A GET every five
-- minutes keeps an instance (and its database connection) ready. Free: a few
-- hundred small requests a day.
select cron.schedule('zracing-warm', '*/5 * * * *',
  $$select net.http_get('https://z-racing-reports.vercel.app/api/interactions')$$);

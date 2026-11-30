# Railway infrastructure (`.railway/railway.ts`)

Railway's deploy settings for the **vigilant-integrity** project (Telegizer API, Guildizer API and bot,
the idle Celery worker, both Postgres databases, Redis and their volumes) live in `railway.ts`.
It replaced `railway.toml`, `railway.worker.toml` and `discord-board/backend/railway.{web,bot}.json`
on 2026-11-29, because Railway is retiring those "Config as Code" files.

## The two rules that matter

1. **Railway does not read this file on `git push`.** A change here does nothing until someone runs
   `railway config apply`. Code still deploys on push as before; only *settings* need an apply.
2. **The file describes the whole project.** A resource missing from `resources` is **deleted** on apply,
   including the databases. Always run `railway config plan` first, and never apply a plan that says
   `destroy` unless that is exactly what you want.

## Plan and apply

```bash
railway login                       # once per machine
railway link -p 1dddbd80-43b1-4547-ae69-09f62368dc00 -s telegram-bot-saas -e production
cd .railway && npm install && cd ..  # installs the `railway` package next to the file (not at the repo root,
                                     # so Railpack keeps building the backend as Python)
railway config plan                 # read-only: shows what would change
railway config apply                # asks for confirmation; refuses destructive changes without --confirm-destructive
```

**Windows / Git Bash:** the `railway` package checks the CLI version by running `$_`, which in Git Bash is a
shell wrapper it cannot execute, so plan/apply fail with "requires Railway CLI 5.42.1 or newer". Point it at the
real binary:

```bash
EXE="$(npm root -g)/@railway/cli/bin/railway.exe"
_="$EXE" "$EXE" config plan
```

## What each service needs (do not remove)

| Service | Critical setting | Why |
|---|---|---|
| `telegram-bot-saas` (api.telegizer.com) | `preDeploy: "python -m backend.migrate"` | Runs migrations before the new version takes traffic. Railway ignores the Procfile `release:` line, so without this, schema changes never reach production. |
| `telegram-bot-saas` | `healthcheck: "/health"`, timeout 300 | Railway only switches traffic once `/health` answers. |
| `Discord Board (web API)` (guild-api.telegizer.com) | gunicorn start command, `/health` | Builds from `discord-board/backend`; without the start command it does not boot. |
| `Discord Bot (worker)` | `python bot.py` | Long-running Discord gateway connection. |
| `celery-worker` | the `echo … && exit 0` start command | Intentionally idle, see below. |

## Restart policy

The IaC format has no restart-policy field. Railway's stored policy for every service is
**restart on failure, up to 10 times** (checked 2026-11-29). The old files had set 3 retries for the two web
APIs and `NEVER` for the idle worker. Accepted as is: a few more retries are harmless, and the idle worker
exits with code 0, which is not a failure, so it never restarts. To change it, use the service's
Settings → Deploy → Restart Policy in the Railway dashboard (apply does not touch it).

## Bringing Celery back

Every job runs inside the web service's in-process scheduler (`_scheduler_loop` in `backend/app.py`). The
worker was idled because each Celery task called `create_app()`, which re-ran migrations, started a duplicate set
of Telegram bots and another scheduler loop every 60 s. That ran up the Railway bill and could deliver
reminders twice.

To re-enable:
1. In `railway.ts`, set the `celery-worker` start command to
   `celery -A backend.scheduler worker --beat --concurrency=1 --max-tasks-per-child=200 --loglevel=info`
   and `railway config apply`.
2. Set `DISABLE_BACKGROUND_THREADS=1` on the **celery-worker** service (its `create_app()` then starts no bots
   or scheduler).
3. Set `USE_CELERY=1` on the **web** service so `.delay()` goes to the broker (`backend/jobs.py`).
4. Remove the job names from `_CELERY_INTERVAL_JOBS` / `_CELERY_DAILY_JOBS` in `backend/app.py`, or they run
   in both places.

The task bodies in `backend/scheduler.py` are unchanged and still Celery-decorated.

## Undo

- **A settings change:** fix `railway.ts` and apply again, or `git revert` the commit and apply.
- **The whole migration:** `railway config migrate undo` restores the old config-file paths saved in
  `.cac-migration.json` (Discord web/bot and celery-worker). Restore the deleted files from git first
  (`git checkout <commit-before-migration> -- railway.toml railway.worker.toml discord-board/backend/railway.web.json discord-board/backend/railway.bot.json`),
  or those services' builds fail with "config file not found". Config-as-Code files stop being read entirely
  on Railway's cutoff (docs: 2027-01-01; the CLI warned 2026-12-01), so this undo only helps until then.

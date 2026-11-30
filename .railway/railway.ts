import { defineRailway, github, postgres, project, redis, service, volume } from "railway/iac";

// Railway Infrastructure as Code for the vigilant-integrity project (Telegizer + Guildizer).
// Replaces railway.toml / railway.worker.toml / discord-board/backend/railway.{web,bot}.json (migrated 2026-11-29).
// How to plan/apply, the restart-policy note and how to bring Celery back: .railway/README.md.
//
// !! This file describes the WHOLE project. A resource left out of `resources` below is DELETED by
// !! `railway config apply` — including the Postgres databases, Redis and their volumes. Always run
// !! `railway config plan` first and never apply a plan that shows "destroy" unless you mean it.
// Railway does NOT read this file on git push; changes reach Railway only via `railway config apply`.

export default defineRailway(() => {
  // Guildizer (Discord) code lives in discord-board/backend; both Discord services build from there.
  const discordBoardSource = github("ItsRayz121/telegram-bot-saas", { branch: "main", checkSuites: false, rootDirectory: "/discord-board/backend" });

  const Redis = redis("Redis", { region: "us-west2" });
  Redis.deploy = { multiRegionConfig: { "us-west2": { numReplicas: 1 } }, startCommand: "/bin/sh -c \"rm -rf $RAILWAY_VOLUME_MOUNT_PATH/lost+found/ && exec docker-entrypoint.sh redis-server --requirepass $REDIS_PASSWORD --save 60 1 --dir $RAILWAY_VOLUME_MOUNT_PATH\"" };
  Redis.networking = { privateNetworkEndpoint: "redis" };
  const PostgresDiscord = postgres("Postgres-Discord", { region: "us-west2" });
  PostgresDiscord.deploy = { multiRegionConfig: { "us-west2": { numReplicas: 1 } } };
  PostgresDiscord.networking = { privateNetworkEndpoint: "postgres-u73i" };
  const Postgres = postgres("Postgres", { region: "us-west2" });
  Postgres.deploy = { multiRegionConfig: { "us-west2": { numReplicas: 1 } } };
  Postgres.networking = { privateNetworkEndpoint: "postgres" };
  const postgresVolumeUto_ = volume("postgres-volume-Uto_", { alerts: { usage: { "100": {}, "80": {}, "95": {} } }, allowOnlineResize: true, region: "us-west2", sizeMB: 5000 });
  const redisVolume = volume("redis-volume", { alerts: { usage: { "100": {}, "80": {}, "95": {} } }, allowOnlineResize: true, region: "us-west2", sizeMB: 500 });
  const postgresVolume = volume("postgres-volume", { alerts: { usage: { "100": {}, "80": {}, "95": {} } }, allowOnlineResize: true, region: "us-west2", sizeMB: 500 });
  const DiscordBoardWebAPI = service("Discord Board (web API)", {
    source: discordBoardSource,
    build: { buildEnvironment: "V3", builder: "RAILPACK", watchPatterns: ["/discord-board/**"] },
    start: "gunicorn app:app --bind 0.0.0.0:$PORT --timeout 120 --worker-class gthread --threads 4",
    healthcheck: "/health",
    healthcheckTimeout: 300,
    replicas: { "us-west2": 1 },
    domains: ["guild-api.telegizer.com"],
    networking: { privateNetworkEndpoint: "discord-board" },
  });
  const DiscordBotWorker = service("Discord Bot (worker)", {
    source: discordBoardSource,
    build: { buildEnvironment: "V3", builder: "RAILPACK", watchPatterns: ["/discord-board/**"] },
    start: "python bot.py",
    replicas: { "us-west2": 1 },
    networking: { privateNetworkEndpoint: "astonishing-transformation" },
  });
  const telegramBotSaas2 = service("telegram-bot-saas", {
    source: github("ItsRayz121/telegram-bot-saas", { branch: "main", checkSuites: false }),
    build: { buildEnvironment: "V3", builder: "RAILPACK" },
    healthcheck: "/health",
    healthcheckTimeout: 300,
    // Runs every migration before the new version takes traffic. Never remove: without it, schema
    // changes silently never reach production (Railway ignores the Procfile "release:" line).
    preDeploy: "python -m backend.migrate",
    replicas: { "us-west2": 1 },
    domains: ["api.telegizer.com"],
  });
  // Intentionally idle: starts, prints a note and exits 0 (costs ~nothing). See .railway/README.md.
  const celeryWorker = service("celery-worker", {
    source: github("ItsRayz121/telegram-bot-saas", { branch: "main", checkSuites: false }),
    build: { buildEnvironment: "V3", builder: "RAILPACK" },
    start: "echo 'celery-worker is intentionally idled — all jobs run in the web service scheduler. See .railway/README.md to re-enable.' && exit 0",
    replicas: { "us-west2": 1 },
  });

  return project("vigilant-integrity", {
    variables: { managed: false },
    resources: [DiscordBoardWebAPI, Redis, PostgresDiscord, DiscordBotWorker, Postgres, telegramBotSaas2, celeryWorker, postgresVolumeUto_, redisVolume, postgresVolume],
  });
});

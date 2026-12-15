# Railway cost plan and open items (2026-12-15)

## Where the money goes

Measured with `railway metrics --all --since 7d` (read-only). CPU is near zero on every service; memory is the bill.

| Service | Memory |
|---|---|
| telegram-bot-saas (Telegram web + bots) | 228 MB |
| Postgres (Telegram) | 156 MB |
| Discord Board (web API) | 106 MB |
| Discord Bot (worker) | 104 MB |
| Postgres-Discord | 88 MB |
| Redis | 12 MB |
| celery-worker | stopped |

About 0.69 GB, roughly $7/month at Railway's ~$10 per GB-month (check the plan and the usage page in the Railway dashboard; these are estimates).

## Steps to lower it (not done yet: each changes live servers)

| # | Change | Saves about | Risk |
|---|---|---|---|
| 1 | Lower Postgres memory (`shared_buffers` 128 MB → ~32 MB) on both databases | 50–80 MB, $0.50–0.80/mo | Low, needs a DB restart |
| 2 | Set `MALLOC_ARENA_MAX=2` on both Discord services (Telegram already has it) | 10–30 MB, $0.10–0.30/mo | Low |
| 3 | Move the Discord database into the main Postgres as a second database | ~88 MB, ~$0.85/mo | Medium: dump, restore, change `DATABASE_URL`, a few minutes down |
| 4 | Run the Discord web API inside the Discord bot service (one service, not two) | ~100 MB, ~$1/mo | Medium: code change + removing a service |
| 5 | Remove Redis if nothing needs it (rate limits already fall back without it) | ~12 MB, ~$0.12/mo | Low, verify first |
| 6 | Delete the stopped `celery-worker` service | $0 (tidy up) | None |

Steps 1–3 bring usage to about $5/month; adding 4 goes below it. On Hobby the bill is then the flat $5 minimum, the floor for always-on bots. The Free plan (3 services, stops when the $5 credit runs out) is not safe for the live product.

Already done (commit e293924): the Discord loops that ran every 15–30 s now run every 30–60 s.

## Open items

- **Linked custom-bot groups (Telegram):** a group added on the official page but run by a linked custom bot keeps its settings and XP on the custom bot's own Group row, not on the official page. Shop taps and games started from the official page work (commit cd35914). Making the official page the single home for those groups is its own project.
- **AI summary for custom-bot groups:** not built. It needs message storage and adds AI cost per group. Build only if wanted.
- **By design, official only:** `/remind` and `/assist` (Assistant Hub), and Discord's "Launch activity" button.

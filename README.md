# WoW Draenor (US) realm status → Discord

Minimal Python monitor that polls Blizzard’s public realm-status GraphQL API and WoW Token JSON endpoint for **Draenor (United States)**, persists the last known state locally, and POSTs a Discord webhook message when status or token changes.

No Blizzard API key required. Stdlib only (no `pip install`).

## What it monitors

For realm **Draenor**, category **United States**:

| Field | Source |
| --- | --- |
| `online` (UP/DOWN) | GraphQL `Realms` |
| `type` (e.g. Normal) | GraphQL |
| `population` | GraphQL (may be `null` during maintenance) |
| `locked_for_new_characters` | GraphQL `realmLockStatus` |
| `locked_for_pct` | GraphQL `realmLockStatus` |
| `locale`, `timezone`, `category` | GraphQL |
| `token_gold` (US retail / worldsoul) | `GET /en-us/worldsoul/us/token` → `priceInGold` |

Data sources (same ones the [server status page](https://worldofwarcraft.blizzard.com/en-us/worldsoul/us/server-status) uses):

- `POST https://worldofwarcraft.blizzard.com/en-us/graphql` with Apollo persisted query hash
- `GET https://worldofwarcraft.blizzard.com/en-us/worldsoul/us/token`

## Setup

```bash
cd wow-draenor-status
cp .env.example .env
# Edit .env and set DISCORD_WEBHOOK_URL to your webhook
```

Create a Discord webhook: Server settings → Integrations → Webhooks → New Webhook → copy URL into `.env`.

## Run (local loop)

```bash
python3 monitor.py
```

Default poll interval is **240 seconds** (~4 min). Override with `POLL_INTERVAL_SECONDS`.

## Run once (cron-friendly)

```bash
RUN_ONCE=1 python3 monitor.py
# or
python3 monitor.py --once
```

Example crontab (every 5 minutes):

```cron
*/5 * * * * cd /path/to/wow-draenor-status && RUN_ONCE=1 /usr/bin/python3 monitor.py >> monitor.log 2>&1
```

## Behavior

- First successful poll writes `state.json` and **does not** spam Discord (unless `NOTIFY_ON_FIRST=1`).
- Later polls compare against `state.json`; only changed fields are posted.
- If `DISCORD_WEBHOOK_URL` is unset, the script still polls and updates state (useful for a dry run).
- Transient fetch errors are logged; the loop keeps running.

## Discord message shape

```
**WoW realm update — Draenor (US)**
Time: `2026-12-02 00:20:00 UTC`

• **status**: `DOWN` → `UP`
• **token**: `407,065` → `410,000` gold
```



## Hosted on GitHub Actions (recommended)

Private repo: https://github.com/jasonh2099/WoW-Realm-Status

A scheduled workflow (`.github/workflows/draenor-status.yml`) runs about every **5 minutes** and also supports **Run workflow** (workflow_dispatch).

1. Repo secret `DISCORD_WEBHOOK_URL` must be set (Settings → Secrets and variables → Actions).
2. Each run restores `state.json` from the Actions cache, polls once, then saves state back — so Discord only fires on real changes (not every run).
3. First run with an empty cache writes initial state and does **not** notify Discord (unless you later set `NOTIFY_ON_FIRST`).

Manual trigger:

```bash
gh workflow run draenor-status.yml --repo jasonh2099/WoW-Realm-Status
```

## Notes

- Blizzard’s GraphQL endpoint expects Apollo Automatic Persisted Queries (APQ). This tool sends the document hash extracted from their realm-status frontend bundle.
- During wide maintenance windows, every realm may report `online: false` and `population: null`; that is still valid data to track.
- EU also has a realm named Draenor; this monitor filters to **United States** only.

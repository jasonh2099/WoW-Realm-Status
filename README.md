# WoW Draenor (US) realm status → Discord

Minimal Python monitor that polls Blizzard’s public realm-status GraphQL API and WoW Token JSON endpoint for **Draenor (United States)**, persists the last known state locally, and POSTs a Discord webhook message only when Draenor **goes UP/DOWN** or the US token moves by a large amount.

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
- Every poll still updates `state.json` with the full snapshot (population, locks, etc.) so comparisons stay correct.
- Discord notifies **only** when:
  1. `online` flips `true` ↔ `false`, or
  2. absolute `|Δ token_gold|` ≥ `TOKEN_JUMP_GOLD` (default **10000**; both up and down).
- Other field changes are logged and saved, but do **not** ping Discord.
- If `DISCORD_WEBHOOK_URL` is unset, the script still polls and updates state (useful for a dry run).
- Transient fetch errors are logged; the loop keeps running.

## Tuning Discord thresholds

| Env var | Default | Meaning |
| --- | --- | --- |
| `TOKEN_JUMP_GOLD` | `10000` | Minimum absolute US token gold change to Discord-notify |

Examples:

```bash
# Notify on ±5k gold token moves
TOKEN_JUMP_GOLD=5000 RUN_ONCE=1 python3 monitor.py

# Local loop with a higher bar
TOKEN_JUMP_GOLD=25000 python3 monitor.py
```

For GitHub Actions, set a repository variable or edit the workflow `env:` block (see `.github/workflows/draenor-status.yml`). Leave unset to keep the default of `10000`.

## Discord message shape

```
**WoW realm update — Draenor (US)**
Time: `2026-12-02 00:20:00 UTC`

• **status**: `DOWN` → `UP`
• **token**: `407,065` → `420,000` gold
```



## Hosted on GitHub Actions (recommended)

Private repo: https://github.com/jasonh2099/WoW-Realm-Status

A scheduled workflow (`.github/workflows/draenor-status.yml`) runs about every **5 minutes** and also supports **Run workflow** (workflow_dispatch).

1. Repo secret `DISCORD_WEBHOOK_URL` must be set (Settings → Secrets and variables → Actions).
2. Each run restores `state.json` from the Actions cache, polls once, then saves state back — so Discord only fires on online flips / large token jumps (not every run, and not on population/lock noise).
3. First run with an empty cache writes initial state and does **not** notify Discord (unless you later set `NOTIFY_ON_FIRST`).
4. Optional: set Actions env `TOKEN_JUMP_GOLD` (default `10000`) to tune the token alert size.

Manual trigger:

```bash
gh workflow run draenor-status.yml --repo jasonh2099/WoW-Realm-Status
```

## Notes

- Blizzard’s GraphQL endpoint expects Apollo Automatic Persisted Queries (APQ). This tool sends the document hash extracted from their realm-status frontend bundle.
- During wide maintenance windows, every realm may report `online: false` and `population: null`; that is still valid data to track.
- EU also has a realm named Draenor; this monitor filters to **United States** only.

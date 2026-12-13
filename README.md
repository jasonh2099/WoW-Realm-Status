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
- Discord **change alerts** fire **only** when:
  1. `online` flips `true` ↔ `false`, or
  2. absolute `|Δ token_gold|` ≥ `TOKEN_JUMP_GOLD` (default **10000**; both up and down).
- Other field changes are logged and saved, but do **not** ping Discord.
- A separate **scheduled report** path (`FORCE_TOKEN_REPORT=1` / `REPORT_ONLY=1`) always posts the current US token (and time) only, even if unchanged. If Draenor **also** flipped UP↔DOWN since the last saved state, that status embed is posted in the **same** webhook call (so a token-report run cannot swallow an offline alert).
- `online` values are normalized (`true`/`false`/`"true"`/`"false"`/`0`/`1`) before compare/notify.
- If `DISCORD_WEBHOOK_URL` is unset, the script still polls and updates state (useful for a dry run).
- Transient fetch errors are logged; the loop keeps running.

## Tests / offline dry-run

No network required:

```bash
python3 test_monitor.py
```

Covers: UP→DOWN and DOWN→UP Discord-worthy flips, string `"false"` coercion, red/green embed colors, and **token-report must still post an offline flip** (fixture state `online=true` → mocked realm `online=false`).

To simulate a flip locally without waiting for maintenance:

```bash
# 1) Seed prior state as UP
printf '%s\n' '{"snapshot":{"realm":"Draenor","online":true,"token_gold":300000}}' > state.json
# 2) Temporarily point fetch at a fixture, or wait for a real DOWN and run:
RUN_ONCE=1 python3 monitor.py
# Expect log: changes: online: True->False  and  posted Discord update
```

## Tuning Discord thresholds

| Env var | Default | Meaning |
| --- | --- | --- |
| `TOKEN_JUMP_GOLD` | `10000` | Minimum absolute US token gold change to Discord-notify |
| `FORCE_TOKEN_REPORT` / `REPORT_ONLY` | unset/false | Always post current token snapshot (one-shot; skips change filters) |
| `HEALTH_PING_HOURS` | `0` (off) | At most one quiet “Monitor OK” embed every N hours when no alert fired |

Examples:

```bash
# Notify on ±5k gold token moves
TOKEN_JUMP_GOLD=5000 RUN_ONCE=1 python3 monitor.py

# Local loop with a higher bar
TOKEN_JUMP_GOLD=25000 python3 monitor.py

# Force a token snapshot now (same path as the daily Actions report)
FORCE_TOKEN_REPORT=1 RUN_ONCE=1 python3 monitor.py
# or
REPORT_ONLY=1 python3 monitor.py --report
```

For GitHub Actions, set a repository variable or edit the workflow `env:` block (see `.github/workflows/draenor-status.yml`). Leave unset to keep the default of `10000`.

## Discord message shapes

Posts use a single Discord **embed** (not plain text). Filters are unchanged.

Change alert embed:

- Title: `Draenor (US) — Realm Update`
- **Status** field: `🔴 DOWN → 🟢 UP` (or the reverse)
- **🪙 Token** field (when jumped): `` `407,065` → `420,000` gold ``
- Color: green on UP, red on DOWN, gold for token-only, blurple if both
- Footer: UTC · America/Vancouver

Scheduled token report embed (token-only):

- Title: `WoW Token Report — US`
- **🪙 Token** field: `` `407,065` gold ``
- Gold accent color; no Draenor online line

## Hosted on GitHub Actions (recommended)

Repo: https://github.com/jasonh2099/WoW-Realm-Status (now **public**)

### ⚠️ Native `schedule` still does not fire

Even after making the repo public and re-nudging crons, Actions history still shows **`event=schedule` = 0**. Manual/`repository_dispatch` runs succeed and Discord posts.

**Required free fix:** drive workflows with an external cron (cron-job.org) via `repository_dispatch`. Step-by-step: **[docs/EXTERNAL_CRON.md](docs/EXTERNAL_CRON.md)**.

Native `schedule` entries remain as a fallback if GitHub starts honoring them later.

### Change alerts

`.github/workflows/draenor-status.yml` triggers on:

| Trigger | Role |
| --- | --- |
| `repository_dispatch` (`draenor-poll`) | **Primary** — external cron |
| `workflow_dispatch` | Manual **Run workflow** |
| `schedule` (`3-59/5`) | Fallback only (historically silent here) |

1. Repo secret `DISCORD_WEBHOOK_URL` must be set (Settings → Secrets and variables → Actions).
2. Each run restores `state.json` from the Actions cache, polls once, then saves state back — so Discord only fires on online flips / large token jumps (not every run, and not on population/lock noise).
3. First run with an empty cache writes initial state and does **not** notify Discord (unless you later set `NOTIFY_ON_FIRST`).
4. Optional: set Actions env `TOKEN_JUMP_GOLD` (default `10000`) to tune the token alert size.
5. **Important:** a successful status poll with Draenor already `online=true` and unchanged is expected to be **silent** in Discord (except the optional health ping below). Only UP↔DOWN flips ping as alerts. Short maintenance windows are **missed** unless something triggers this workflow about every 5 minutes (`draenor-poll` repository_dispatch) — native `schedule` alone has been ~daily here.
6. `HEALTH_PING_HOURS=24` posts a small **Monitor OK** embed at most once per day when nothing else changed, so you can see the scheduler is alive.

### Daily token reports (9:00 / 17:00 America/Vancouver intent)

`.github/workflows/daily-token-report.yml` posts the current US token (time + gold only) via `FORCE_TOKEN_REPORT=1`.

| Trigger | Role |
| --- | --- |
| `repository_dispatch` (`token-report`) | **Primary** — external cron (set local times in cron-job.org) |
| `workflow_dispatch` | Manual report |
| `schedule` (`3 17` / `3 1` UTC) | Fallback only (PST intent; DST shifts local clock) |

### Verify manually (UI)

1. Open [Actions → Draenor status poll](https://github.com/jasonh2099/WoW-Realm-Status/actions/workflows/draenor-status.yml)
2. Click **Run workflow** → branch `main` → **Run workflow**
3. Open the new run → **poll** job → **Poll Draenor (once)**
4. Expect a line like `Draenor online=True ...` and either `posted Discord update` (flip happened), `posted Discord health ping`, or `no changes (online=True; Discord only on true↔false flips ...)` (quiet is correct when health ping is not due)

CLI:

```bash
gh workflow run draenor-status.yml --repo jasonh2099/WoW-Realm-Status
gh workflow run daily-token-report.yml --repo jasonh2099/WoW-Realm-Status
```

## Notes

- Blizzard’s GraphQL endpoint expects Apollo Automatic Persisted Queries (APQ). This tool sends the document hash extracted from their realm-status frontend bundle.
- During wide maintenance windows, every realm may report `online: false` and `population: null`; that is still valid data to track.
- EU also has a realm named Draenor; this monitor filters to **United States** only.

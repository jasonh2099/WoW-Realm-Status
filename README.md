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
- A separate **scheduled report** path (`FORCE_TOKEN_REPORT=1` / `REPORT_ONLY=1`) always posts the current US token (and time) only, even if unchanged.
- If `DISCORD_WEBHOOK_URL` is unset, the script still polls and updates state (useful for a dry run).
- Transient fetch errors are logged; the loop keeps running.

## Tuning Discord thresholds

| Env var | Default | Meaning |
| --- | --- | --- |
| `TOKEN_JUMP_GOLD` | `10000` | Minimum absolute US token gold change to Discord-notify |
| `FORCE_TOKEN_REPORT` / `REPORT_ONLY` | unset/false | Always post current token snapshot (one-shot; skips change filters) |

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

Private repo: https://github.com/jasonh2099/WoW-Realm-Status

### Change alerts (every ~5 minutes)

`.github/workflows/draenor-status.yml` runs about every **5 minutes** (`3-59/5`) and also supports **Run workflow** (workflow_dispatch).

1. Repo secret `DISCORD_WEBHOOK_URL` must be set (Settings → Secrets and variables → Actions).
2. Each run restores `state.json` from the Actions cache, polls once, then saves state back — so Discord only fires on online flips / large token jumps (not every run, and not on population/lock noise).
3. First run with an empty cache writes initial state and does **not** notify Discord (unless you later set `NOTIFY_ON_FIRST`).
4. Optional: set Actions env `TOKEN_JUMP_GOLD` (default `10000`) to tune the token alert size.
5. **Important:** a successful status poll with Draenor already `online=true` and unchanged is expected to be **silent** in Discord. Only UP↔DOWN flips ping.

### Daily token reports (9:00 / 17:00 America/Vancouver intent)

`.github/workflows/daily-token-report.yml` posts the current US token (time + gold only) twice a day via `FORCE_TOKEN_REPORT=1`, independent of change alerts.

GitHub Actions cron is **UTC-only**. Crons used:

| Cron (UTC) | Intent (America/Vancouver) |
| --- | --- |
| `3 17 * * *` | ~09:03 Pacific **Standard** Time |
| `3 1 * * *` | ~17:03 Pacific **Standard** Time |

**DST caveat:** during Pacific Daylight Time these fire one hour later locally (~10:03 / ~18:03 PDT). Prefer America/Vancouver intent; adjust the UTC crons if you need strict PDT clock times.

**Schedule reliability:** GitHub can delay or drop `schedule` runs under load; private-repo crons sometimes need a cron-expression commit to re-register. If Actions shows only `workflow_dispatch` history for hours, check for `event=schedule` runs and re-nudge cron if needed. Making the repo public (or GitHub Pro) can also improve schedule reliability while keeping the webhook in Actions secrets.

### Verify manually (UI)

1. Open [Actions → Draenor status poll](https://github.com/jasonh2099/WoW-Realm-Status/actions/workflows/draenor-status.yml)
2. Click **Run workflow** → branch `main` → **Run workflow**
3. Open the new run → **poll** job → **Poll Draenor (once)**
4. Expect a line like `Draenor online=True ...` and either `posted Discord update` (flip happened) or `no changes (online=True; Discord only on true↔false flips ...)` (quiet is correct)

CLI:

```bash
gh workflow run draenor-status.yml --repo jasonh2099/WoW-Realm-Status
gh workflow run daily-token-report.yml --repo jasonh2099/WoW-Realm-Status
```

## Notes

- Blizzard’s GraphQL endpoint expects Apollo Automatic Persisted Queries (APQ). This tool sends the document hash extracted from their realm-status frontend bundle.
- During wide maintenance windows, every realm may report `online: false` and `population: null`; that is still valid data to track.
- EU also has a realm named Draenor; this monitor filters to **United States** only.

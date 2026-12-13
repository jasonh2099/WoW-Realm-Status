# External cron (required — native schedule still silent)

## Why

Offline Discord alerts require observing Draenor while it is actually `online=false`. Tuesday maintenance windows are often ~1–2 hours; a poll that only runs ~daily will see `online=true` before and after and **never** emit UP↔DOWN.

Evidence (2026-12-13 America/Vancouver):

| Filter (`draenor-status.yml`) | Count / notes |
| --- | --- |
| `event=repository_dispatch` (`draenor-poll`) | **3 total**, all on **2026-12-02** (agent smoke) — **no ongoing 5‑min external cron** |
| `event=schedule` | Fires, but only ~**1×/day** (not every 5 min) — missed Dec 9 maintenance `15:00–17:15 UTC` |
| Daily `token-report` | Works (token embeds post); large `\|Δtoken\|` on sparse polls also Discord |

Repo is **public**; Discord webhook works (token jump embeds confirmed in Actions logs). **Keep `draenor-poll` on an external 5‑minute cron** or offline windows will keep being missed.

## Recommended free fix: cron-job.org → `repository_dispatch`

Keep the repo private. Trigger Actions from a free external cron that hits the GitHub API.

### 1. Create a GitHub token

Create a **fine-grained personal access token** (or classic PAT with `repo` scope):

1. GitHub → Settings → Developer settings → Personal access tokens
2. Fine-grained token → Resource owner = you → Repository access = **Only select** → `WoW-Realm-Status`
3. Permissions → **Contents: Read and write** (Metadata is included automatically)  
   `POST /repos/.../dispatches` requires **Contents write**, not Actions write.  
   (classic PAT: `repo` is enough)
4. Copy the token once; store it only in cron-job.org (never commit it)

### Troubleshooting: cron-job.org “Forbidden” / HTTP 403

Expected success: **204 No Content**. GitHub’s accepted-permission header is `contents=write`.

cron-job.org’s *“Forbidden: the server refused…”* text means the **destination returned HTTP 403**. For this API: **401** ≈ bad/missing `Bearer` auth; **403** ≈ token accepted but not allowed to dispatch; **422** ≈ auth OK, body invalid; **204** ≈ success.

If Contents is already **Read and write** and cron HTTP auth is off, check in this order:

1. **Authorization value** — Key exactly `Authorization`; Value exactly `Bearer ` + token (space after Bearer). Not token-only, not `Bearer` without a space, not `<YOUR_PAT>`. Tab out of the Value field before Test Run (cron-job.org commits header values on blur).
2. **Header keys** — separate rows for `Accept`, `Authorization`, `Content-Type` (not `Auth`).
3. **Fine-grained scope** — Resource owner = repo owner; **Only select repositories** includes `WoW-Realm-Status` (not public-only); Contents **Read and write**; not expired. Prefer **Regenerate** / new token after permission changes, then paste the new secret into cron-job.org.
4. **PAT account** — the GitHub user who owns the PAT must own/admin this repo.
5. **Classic PAT alternate** — classic token with full **`repo`** scope (fast way to bypass fine-grained quirks).
6. **POST + body** — method **POST**; body `{"event_type":"draenor-poll"}`; `Content-Type: application/json` (empty/`{}` body → **422**, not 403; GET → **404**).
7. **Local curl / IMPORT FROM CURL** — if curl returns **204** but cron still Forbidden, the cron headers/UI are wrong; import the curl below. If curl returns **403** with `Resource not accessible by personal access token`, fix token/repo selection (steps 3–5).

```bash
printf 'Token: '; read -rs TOKEN; echo
curl -sS -o /tmp/gh-dispatch.body -w 'HTTP %{http_code}\n' -X POST \
  -H 'Accept: application/vnd.github+json' \
  -H "Authorization: Bearer ${TOKEN}" \
  -H 'Content-Type: application/json' \
  -H 'X-GitHub-Api-Version: 2022-11-28' \
  https://api.github.com/repos/jasonh2099/WoW-Realm-Status/dispatches \
  -d '{"event_type":"draenor-poll"}'
head -c 400 /tmp/gh-dispatch.body; echo
unset TOKEN
```

IMPORT FROM CURL template (replace `YOUR_TOKEN` only in the cron UI):

```bash
curl -X POST \
  -H 'Accept: application/vnd.github+json' \
  -H 'Authorization: Bearer YOUR_TOKEN' \
  -H 'Content-Type: application/json' \
  -H 'X-GitHub-Api-Version: 2022-11-28' \
  -d '{"event_type":"draenor-poll"}' \
  https://api.github.com/repos/jasonh2099/WoW-Realm-Status/dispatches
```

### 2. Status poll every 5 minutes

1. Sign up at [https://cron-job.org](https://cron-job.org) (free)
2. Create cronjob:
   - **URL:** `https://api.github.com/repos/jasonh2099/WoW-Realm-Status/dispatches`
   - **Schedule:** every 5 minutes
   - **Request method:** `POST`
   - **Headers:**
     - `Accept: application/vnd.github+json`
     - `Authorization: Bearer YOUR_GITHUB_TOKEN`
     - `X-GitHub-Api-Version: 2022-11-28`
     - `Content-Type: application/json`
   - **Body:**

```json
{"event_type":"draenor-poll"}
```

Expected HTTP response: **204 No Content**.

### 3. Daily token reports (≈09:00 / 17:00 America/Vancouver)

Create two more cronjobs with the same URL/headers, body:

```json
{"event_type":"token-report"}
```

| Intent (America/Vancouver) | cron-job.org time (use America/Vancouver timezone if offered) |
| --- | --- |
| ~09:00 | `0 9 * * *` |
| ~17:00 | `0 17 * * *` |

If the UI is UTC-only, convert with DST in mind (PST = UTC−8, PDT = UTC−7).

### 4. Verify

1. Wait for the next 5-minute tick (or click “Run now” in cron-job.org)
2. Actions → **Draenor status poll** should show a run with event **`repository_dispatch`**
3. Job log should include `Draenor online=…` and either a Discord post line or the quiet “no changes” line
4. With `HEALTH_PING_HOURS=24` (set in the status workflow), Discord gets a small **Monitor OK** embed about once per day when nothing else changed

### curl smoke test

```bash
curl -sS -o /dev/null -w "%{http_code}\n" -X POST \
  -H "Accept: application/vnd.github+json" \
  -H "Authorization: Bearer YOUR_GITHUB_TOKEN" \
  -H "X-GitHub-Api-Version: 2022-11-28" \
  https://api.github.com/repos/jasonh2099/WoW-Realm-Status/dispatches \
  -d '{"event_type":"draenor-poll"}'
```

`204` = success. Then check Actions.

## Note on public visibility

This repo is already **public**. That did **not** immediately restore `schedule` runs. Keep using external cron until Actions history shows `event=schedule` runs appearing on their own.

## Manual triggers (no cron)

- UI: Actions → workflow → **Run workflow**
- CLI:

```bash
gh workflow run draenor-status.yml --repo jasonh2099/WoW-Realm-Status
gh workflow run daily-token-report.yml --repo jasonh2099/WoW-Realm-Status
```

- API `repository_dispatch` (same as cron-job.org bodies above)

## Secrets

- Discord: Actions repository secret **`DISCORD_WEBHOOK_URL`** (never commit)
- GitHub PAT: only in the external cron provider

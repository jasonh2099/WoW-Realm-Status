#!/usr/bin/env python3
"""Minimal WoW Draenor (US) realm status + token monitor → Discord webhook."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Vancouver")

# Persisted-query documentId from Blizzard's realm-status bundle (APQ required).
REALM_QUERY_HASH = "e890f42a5375f136b9f9165408fb2bc372cc5f88be0b21e7dc681a70d9999c67"
GRAPHQL_URL = "https://worldofwarcraft.blizzard.com/en-us/graphql"
TOKEN_URL = "https://worldofwarcraft.blizzard.com/en-us/worldsoul/us/token"
COMPOUND_SLUG = "worldsoul-us"
REALM_NAME = "Draenor"
REALM_CATEGORY = "United States"

ROOT = Path(__file__).resolve().parent
DEFAULT_STATE_FILE = ROOT / "state.json"
USER_AGENT = "wow-draenor-status-monitor/1.0 (+local)"


def load_dotenv(path: Path) -> None:
    """Tiny .env loader (no external dependency). Does not override existing env."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = value


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def env_truthy(name: str) -> bool:
    return os.environ.get(name, "").lower() in {"1", "true", "yes"}


def http_json(url: str, payload: dict[str, Any] | None = None) -> Any:
    headers = {
        "Accept": "application/json",
        "Accept-Language": "en-us",
        "User-Agent": USER_AGENT,
        "Origin": "https://worldofwarcraft.blizzard.com",
        "Referer": "https://worldofwarcraft.blizzard.com/en-us/worldsoul/us/server-status",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} for {url}: {body[:500]}") from exc


def fetch_realm() -> dict[str, Any]:
    payload = {
        "operationName": "GetRealmStatusData",
        "variables": {"input": {"compoundRegionGameVersionSlug": COMPOUND_SLUG}},
        "extensions": {"persistedQuery": {"version": 1, "sha256Hash": REALM_QUERY_HASH}},
    }
    data = http_json(GRAPHQL_URL, payload)
    realms = ((data or {}).get("data") or {}).get("Realms") or []
    matches = [
        r
        for r in realms
        if r
        and (r.get("name") or "").lower() == REALM_NAME.lower()
        and (r.get("category") or "") == REALM_CATEGORY
    ]
    if not matches:
        raise RuntimeError(
            f"Realm {REALM_NAME!r} ({REALM_CATEGORY}) not found in GraphQL response "
            f"({len(realms)} realms returned)"
        )
    return matches[0]


def fetch_token() -> int | None:
    try:
        data = http_json(TOKEN_URL)
    except Exception as exc:  # noqa: BLE001 — token is optional; keep polling realm
        print(f"warning: token fetch failed: {exc}", file=sys.stderr)
        return None
    if not isinstance(data, dict):
        return None
    price = data.get("priceInGold")
    if price is None:
        price = data.get("gameToken")
    if price is None:
        return None
    return int(price)


def snapshot_from_realm(realm: dict[str, Any], token: int | None) -> dict[str, Any]:
    lock = realm.get("realmLockStatus") or {}
    rtype = realm.get("type") or {}
    pop = realm.get("population") or {}
    return {
        "realm": realm.get("name"),
        "slug": realm.get("slug"),
        "category": realm.get("category"),
        "locale": realm.get("locale"),
        "timezone": realm.get("timezone"),
        "online": realm.get("online"),
        "type": rtype.get("name") or rtype.get("enum"),
        "population": pop.get("name") or pop.get("enum"),
        "locked_for_new_characters": lock.get("isLockedForNewCharacters"),
        "locked_for_pct": lock.get("isLockedForPct"),
        "token_gold": token,
    }


def load_state(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"warning: could not read state file ({exc}); treating as fresh", file=sys.stderr)
        return None


def save_state(path: Path, snapshot: dict[str, Any]) -> None:
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "snapshot": snapshot,
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def diff_fields(old: dict[str, Any], new: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    keys = [
        "online",
        "type",
        "population",
        "locked_for_new_characters",
        "locked_for_pct",
        "token_gold",
        "locale",
        "timezone",
        "category",
    ]
    changes: list[tuple[str, Any, Any]] = []
    for key in keys:
        if old.get(key) != new.get(key):
            changes.append((key, old.get(key), new.get(key)))
    return changes


def is_online_flip(old: Any, new: Any) -> bool:
    """True↔False only; ignore unknown/None transitions for Discord."""
    return isinstance(old, bool) and isinstance(new, bool) and old != new


def is_token_jump(old: Any, new: Any, threshold: int) -> bool:
    """Absolute gold delta ≥ threshold (increase or decrease). Skip if either side missing."""
    if old is None or new is None:
        return False
    try:
        return abs(int(new) - int(old)) >= threshold
    except (TypeError, ValueError):
        return False


def discord_worthy_changes(
    changes: list[tuple[str, Any, Any]],
    *,
    token_jump_gold: int,
) -> list[tuple[str, Any, Any]]:
    """Discord only on online flips or large token jumps; other diffs stay state-only."""
    worthy: list[tuple[str, Any, Any]] = []
    for key, old, new in changes:
        if key == "online" and is_online_flip(old, new):
            worthy.append((key, old, new))
        elif key == "token_gold" and is_token_jump(old, new, token_jump_gold):
            worthy.append((key, old, new))
    return worthy


def format_value(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if value is None:
        return "unknown"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def format_online(value: Any) -> str:
    if value is True:
        return "UP"
    if value is False:
        return "DOWN"
    return "unknown"


def format_when(when: datetime) -> str:
    utc = when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    # Prefer zone name over %Z — some tzdata builds label Vancouver oddly (e.g. "MST").
    local_dt = when.astimezone(PACIFIC)
    local = local_dt.strftime("%Y-%m-%d %H:%M:%S") + " America/Vancouver"
    return f"`{utc}` / `{local}`"


def build_discord_content(realm_name: str, changes: list[tuple[str, Any, Any]], when: datetime) -> str:
    lines = [
        f"**WoW realm update — {realm_name} (US)**",
        f"Time: {format_when(when)}",
        "",
    ]
    for key, old, new in changes:
        if key == "online":
            lines.append(f"• **status**: `{format_online(old)}` → `{format_online(new)}`")
        elif key == "token_gold":
            lines.append(f"• **token**: `{format_value(old)}` → `{format_value(new)}` gold")
        else:
            label = key.replace("_", " ")
            lines.append(f"• **{label}**: `{format_value(old)}` → `{format_value(new)}`")
    return "\n".join(lines)


def build_token_report_content(snapshot: dict[str, Any], when: datetime) -> str:
    """Scheduled snapshot: current US token price (and time), even if unchanged."""
    return "\n".join(
        [
            "**WoW token report — US**",
            f"Time: {format_when(when)}",
            "",
            f"• **token**: `{format_value(snapshot.get('token_gold'))}` gold",
        ]
    )


def post_discord(webhook_url: str, content: str) -> None:
    payload = {"content": content[:1900]}
    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Discord webhook HTTP {exc.code}: {body[:500]}") from exc


def poll_once(
    state_path: Path,
    webhook_url: str | None,
    *,
    notify_on_first: bool,
    token_jump_gold: int,
    force_token_report: bool = False,
) -> int:
    realm = fetch_realm()
    token = fetch_token()
    snapshot = snapshot_from_realm(realm, token)
    now = datetime.now(timezone.utc)

    prev = load_state(state_path)
    prev_snap = (prev or {}).get("snapshot") if isinstance(prev, dict) else None

    print(
        f"[{now.strftime('%Y-%m-%d %H:%M:%S UTC')}] "
        f"{snapshot['realm']} online={snapshot['online']} "
        f"pop={snapshot['population']} type={snapshot['type']} "
        f"token={snapshot['token_gold']}"
    )

    # Scheduled report path: always refresh state and post current token price.
    if force_token_report:
        save_state(state_path, snapshot)
        if not webhook_url:
            print("DISCORD_WEBHOOK_URL unset; skipping token report", file=sys.stderr)
            return 0
        post_discord(webhook_url, build_token_report_content(snapshot, now))
        print("posted scheduled Discord token report")
        return 0

    if not isinstance(prev_snap, dict):
        save_state(state_path, snapshot)
        if notify_on_first and webhook_url:
            content = (
                f"**WoW realm monitor started — {REALM_NAME} (US)**\n"
                f"Time: {format_when(now)}\n\n"
                f"• **status**: `{format_online(snapshot['online'])}`\n"
                f"• **token**: `{format_value(snapshot['token_gold'])}` gold"
            )
            post_discord(webhook_url, content)
            print("posted initial Discord snapshot")
        else:
            print("saved initial state (no Discord notify)")
        return 0

    changes = diff_fields(prev_snap, snapshot)
    # Always persist full snapshot so ignored fields still baseline correctly.
    save_state(state_path, snapshot)
    if not changes:
        print(
            "no changes "
            f"(online={snapshot.get('online')!r}; Discord only on true↔false flips "
            f"or |Δtoken|≥{token_jump_gold})"
        )
        return 0

    print("changes:", ", ".join(f"{k}: {o!r}->{n!r}" for k, o, n in changes))
    notify = discord_worthy_changes(changes, token_jump_gold=token_jump_gold)
    ignored = [k for k, _, _ in changes if k not in {n[0] for n in notify}]
    if ignored:
        print("ignored for Discord:", ", ".join(ignored))
    if not notify:
        print(
            "no Discord-worthy changes (state updated); "
            "online alerts require a true↔false flip"
        )
        return 0

    if not webhook_url:
        print("DISCORD_WEBHOOK_URL unset; skipping notify", file=sys.stderr)
        return 0

    post_discord(webhook_url, build_discord_content(REALM_NAME, notify, now))
    print("posted Discord update")
    return 0


def main(argv: list[str]) -> int:
    load_dotenv(ROOT / ".env")

    once = "--once" in argv or env_truthy("RUN_ONCE")
    notify_on_first = env_truthy("NOTIFY_ON_FIRST")
    # Either flag forces a scheduled-style token snapshot (skips change-alert filters).
    force_token_report = (
        env_truthy("FORCE_TOKEN_REPORT")
        or env_truthy("REPORT_ONLY")
        or "--report" in argv
    )
    interval = env_int("POLL_INTERVAL_SECONDS", 240)  # default ~4 minutes
    token_jump_gold = env_int("TOKEN_JUMP_GOLD", 10000)
    if token_jump_gold < 0:
        print("warning: TOKEN_JUMP_GOLD < 0; clamping to 0", file=sys.stderr)
        token_jump_gold = 0
    state_path = Path(os.environ.get("STATE_FILE", str(DEFAULT_STATE_FILE))).expanduser()
    webhook_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip() or None

    if interval < 60:
        print("warning: POLL_INTERVAL_SECONDS < 60; clamping to 60", file=sys.stderr)
        interval = 60

    if not webhook_url:
        print(
            "note: DISCORD_WEBHOOK_URL is not set; will poll and persist state only",
            file=sys.stderr,
        )

    if force_token_report and not once:
        # Report mode is a one-shot path (cron / Actions); do not loop.
        once = True

    if once:
        return poll_once(
            state_path,
            webhook_url,
            notify_on_first=notify_on_first,
            token_jump_gold=token_jump_gold,
            force_token_report=force_token_report,
        )

    print(
        f"polling every {interval}s; state={state_path}; "
        f"token_jump_gold={token_jump_gold}"
    )
    while True:
        try:
            poll_once(
                state_path,
                webhook_url,
                notify_on_first=notify_on_first,
                token_jump_gold=token_jump_gold,
                force_token_report=False,
            )
            notify_on_first = False
        except Exception as exc:  # noqa: BLE001 — keep loop alive across transient failures
            print(f"error: {exc}", file=sys.stderr)
        time.sleep(interval)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

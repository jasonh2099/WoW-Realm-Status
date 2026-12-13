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


def normalize_online(value: Any) -> bool | None:
    """
    Coerce Blizzard/JSON online flags to bool.

    GraphQL usually returns JSON booleans, but lock-status fields on the same
    payload are compared as the strings "true"/"false" in Blizzard's own UI —
    accept those (and 0/1) so offline transitions are never dropped as non-bool.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1) and type(value) is not bool:
        # bool is a subclass of int; handled above. Only bare 0/1 here.
        return bool(int(value))
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "1", "yes", "up", "online"}:
            return True
        if text in {"false", "0", "no", "down", "offline"}:
            return False
    return None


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
        "online": normalize_online(realm.get("online")),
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


def save_state(
    path: Path,
    snapshot: dict[str, Any],
    *,
    last_health_ping_at: str | None = None,
    prev: dict[str, Any] | None = None,
) -> None:
    payload: dict[str, Any] = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "snapshot": snapshot,
    }
    # Preserve prior health-ping timestamp unless this save records a new one.
    prior_ping = None if not isinstance(prev, dict) else prev.get("last_health_ping_at")
    ping = last_health_ping_at if last_health_ping_at is not None else prior_ping
    if isinstance(ping, str) and ping.strip():
        payload["last_health_ping_at"] = ping.strip()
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
    """UP↔DOWN only (both sides known); ignore unknown/None transitions for Discord."""
    old_b = normalize_online(old)
    new_b = normalize_online(new)
    return old_b is not None and new_b is not None and old_b != new_b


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


# Discord embed colors (tasteful, not neon spam).
COLOR_UP = 0x57F287  # Discord green
COLOR_DOWN = 0xED4245  # Discord red
COLOR_TOKEN = 0xF1C40F  # gold
COLOR_NEUTRAL = 0x5865F2  # blurple (mixed / startup)


def format_value(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if value is None:
        return "unknown"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def format_online(value: Any) -> str:
    """Plain UP/DOWN label (logs / fallbacks)."""
    normalized = normalize_online(value)
    if normalized is True:
        return "UP"
    if normalized is False:
        return "DOWN"
    return "unknown"


def format_online_status(value: Any) -> str:
    """Emoji + UP/DOWN for Discord embeds."""
    normalized = normalize_online(value)
    if normalized is True:
        return "🟢 UP"
    if normalized is False:
        return "🔴 DOWN"
    return "⚪ unknown"


def format_when_footer(when: datetime) -> str:
    utc = when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    # Prefer zone name over %Z — some tzdata builds label Vancouver oddly (e.g. "MST").
    local_dt = when.astimezone(PACIFIC)
    local = local_dt.strftime("%Y-%m-%d %H:%M:%S") + " America/Vancouver"
    return f"{utc} · {local}"


def _embed_base(title: str, *, color: int, when: datetime) -> dict[str, Any]:
    return {
        "title": title,
        "color": color,
        "timestamp": when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "footer": {"text": format_when_footer(when)},
    }


def build_change_embed(
    realm_name: str,
    changes: list[tuple[str, Any, Any]],
    when: datetime,
) -> dict[str, Any]:
    """Compact change-alert embed: status flips and/or large token jumps only."""
    fields: list[dict[str, Any]] = []
    online_new: Any = None
    has_online = False
    has_token = False

    for key, old, new in changes:
        if key == "online":
            has_online = True
            online_new = new
            fields.append(
                {
                    "name": "Status",
                    "value": f"{format_online_status(old)} → {format_online_status(new)}",
                    "inline": True,
                }
            )
        elif key == "token_gold":
            has_token = True
            fields.append(
                {
                    "name": "🪙 Token",
                    "value": f"`{format_value(old)}` → `{format_value(new)}` gold",
                    "inline": True,
                }
            )
        else:
            label = key.replace("_", " ").title()
            fields.append(
                {
                    "name": label,
                    "value": f"`{format_value(old)}` → `{format_value(new)}`",
                    "inline": True,
                }
            )

    if has_online and not has_token:
        color = COLOR_UP if normalize_online(online_new) is True else COLOR_DOWN
    elif has_token and not has_online:
        color = COLOR_TOKEN
    else:
        color = COLOR_NEUTRAL

    embed = _embed_base(f"{realm_name} (US) — Realm Update", color=color, when=when)
    embed["fields"] = fields
    return embed


def build_token_report_embed(snapshot: dict[str, Any], when: datetime) -> dict[str, Any]:
    """Scheduled snapshot: current US token (and time) only — no Draenor status line."""
    embed = _embed_base("WoW Token Report — US", color=COLOR_TOKEN, when=when)
    embed["fields"] = [
        {
            "name": "🪙 Token",
            "value": f"`{format_value(snapshot.get('token_gold'))}` gold",
            "inline": True,
        }
    ]
    return embed


def build_startup_embed(snapshot: dict[str, Any], when: datetime) -> dict[str, Any]:
    """Optional first-run snapshot when NOTIFY_ON_FIRST is set."""
    embed = _embed_base(f"{REALM_NAME} (US) — Monitor Started", color=COLOR_NEUTRAL, when=when)
    embed["fields"] = [
        {
            "name": "Status",
            "value": format_online_status(snapshot.get("online")),
            "inline": True,
        },
        {
            "name": "🪙 Token",
            "value": f"`{format_value(snapshot.get('token_gold'))}` gold",
            "inline": True,
        },
    ]
    return embed


def build_health_embed(snapshot: dict[str, Any], when: datetime) -> dict[str, Any]:
    """Low-noise keep-alive: confirms the monitor ran without spamming alerts."""
    embed = _embed_base(f"{REALM_NAME} (US) — Monitor OK", color=COLOR_NEUTRAL, when=when)
    embed["description"] = "Scheduled poll succeeded (no status/token alert)."
    embed["fields"] = [
        {
            "name": "Status",
            "value": format_online_status(snapshot.get("online")),
            "inline": True,
        },
        {
            "name": "🪙 Token",
            "value": f"`{format_value(snapshot.get('token_gold'))}` gold",
            "inline": True,
        },
    ]
    return embed


def parse_iso_datetime(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def health_ping_due(prev: dict[str, Any] | None, *, hours: int, now: datetime) -> bool:
    """True when HEALTH_PING_HOURS > 0 and enough time has passed since last ping."""
    if hours <= 0:
        return False
    last = parse_iso_datetime((prev or {}).get("last_health_ping_at"))
    if last is None:
        return True
    return (now - last).total_seconds() >= hours * 3600


def post_discord(
    webhook_url: str,
    *,
    embeds: list[dict[str, Any]] | None = None,
    content: str | None = None,
) -> None:
    """POST a Discord webhook. Prefer embeds; never log the webhook URL."""
    payload: dict[str, Any] = {}
    if content:
        payload["content"] = content[:1900]
    if embeds:
        payload["embeds"] = embeds[:10]
    if not payload:
        raise ValueError("Discord payload needs content or embeds")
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


def try_health_ping(
    webhook_url: str | None,
    *,
    prev: dict[str, Any] | None,
    snapshot: dict[str, Any],
    now: datetime,
    health_ping_hours: int,
) -> str | None:
    """
    Post a quiet keep-alive embed at most once per HEALTH_PING_HOURS.
    Returns the new last_health_ping_at ISO string when a ping was posted; else None.
    """
    if not health_ping_due(prev, hours=health_ping_hours, now=now):
        return None
    if not webhook_url:
        print("DISCORD_WEBHOOK_URL unset; skipping health ping", file=sys.stderr)
        return None
    post_discord(webhook_url, embeds=[build_health_embed(snapshot, now)])
    print(f"posted Discord health ping (every {health_ping_hours}h)")
    return now.isoformat()


def poll_once(
    state_path: Path,
    webhook_url: str | None,
    *,
    notify_on_first: bool,
    token_jump_gold: int,
    force_token_report: bool = False,
    health_ping_hours: int = 0,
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

    # Scheduled report path: always refresh state and post current token.
    # Still emit online UP↔DOWN embeds here — otherwise a token-report run that
    # lands during maintenance would save online=false and swallow the offline alert.
    if force_token_report:
        embeds: list[dict[str, Any]] = []
        if isinstance(prev_snap, dict):
            online_flips = [
                (key, old, new)
                for key, old, new in diff_fields(prev_snap, snapshot)
                if key == "online" and is_online_flip(old, new)
            ]
            if online_flips:
                print(
                    "online flip during token report:",
                    ", ".join(f"{o!r}->{n!r}" for _, o, n in online_flips),
                )
                embeds.append(build_change_embed(REALM_NAME, online_flips, now))
        save_state(state_path, snapshot, prev=prev)
        if not webhook_url:
            print("DISCORD_WEBHOOK_URL unset; skipping token report", file=sys.stderr)
            return 0
        embeds.append(build_token_report_embed(snapshot, now))
        post_discord(webhook_url, embeds=embeds)
        if len(embeds) > 1:
            print("posted Discord online flip + scheduled token report")
        else:
            print("posted scheduled Discord token report")
        return 0

    if not isinstance(prev_snap, dict):
        save_state(state_path, snapshot, prev=prev)
        if notify_on_first and webhook_url:
            post_discord(webhook_url, embeds=[build_startup_embed(snapshot, now)])
            print("posted initial Discord snapshot")
        else:
            print("saved initial state (no Discord notify)")
        return 0

    changes = diff_fields(prev_snap, snapshot)
    if not changes:
        print(
            "no changes "
            f"(online={snapshot.get('online')!r}; Discord only on true↔false flips "
            f"or |Δtoken|≥{token_jump_gold})"
        )
        ping_at = try_health_ping(
            webhook_url,
            prev=prev,
            snapshot=snapshot,
            now=now,
            health_ping_hours=health_ping_hours,
        )
        save_state(state_path, snapshot, last_health_ping_at=ping_at, prev=prev)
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
        ping_at = try_health_ping(
            webhook_url,
            prev=prev,
            snapshot=snapshot,
            now=now,
            health_ping_hours=health_ping_hours,
        )
        save_state(state_path, snapshot, last_health_ping_at=ping_at, prev=prev)
        return 0

    if not webhook_url:
        print("DISCORD_WEBHOOK_URL unset; skipping notify", file=sys.stderr)
        save_state(state_path, snapshot, prev=prev)
        return 0

    post_discord(webhook_url, embeds=[build_change_embed(REALM_NAME, notify, now)])
    save_state(state_path, snapshot, prev=prev)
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
    health_ping_hours = env_int("HEALTH_PING_HOURS", 0)
    if token_jump_gold < 0:
        print("warning: TOKEN_JUMP_GOLD < 0; clamping to 0", file=sys.stderr)
        token_jump_gold = 0
    if health_ping_hours < 0:
        print("warning: HEALTH_PING_HOURS < 0; clamping to 0", file=sys.stderr)
        health_ping_hours = 0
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
            health_ping_hours=health_ping_hours,
        )

    print(
        f"polling every {interval}s; state={state_path}; "
        f"token_jump_gold={token_jump_gold}; "
        f"health_ping_hours={health_ping_hours}"
    )
    while True:
        try:
            poll_once(
                state_path,
                webhook_url,
                notify_on_first=notify_on_first,
                token_jump_gold=token_jump_gold,
                force_token_report=False,
                health_ping_hours=health_ping_hours,
            )
            notify_on_first = False
        except Exception as exc:  # noqa: BLE001 — keep loop alive across transient failures
            print(f"error: {exc}", file=sys.stderr)
        time.sleep(interval)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

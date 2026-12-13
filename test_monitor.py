#!/usr/bin/env python3
"""Focused unit tests for Draenor online flip → Discord notify behavior."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import monitor


class NormalizeOnlineTests(unittest.TestCase):
    def test_bool_passthrough(self) -> None:
        self.assertIs(monitor.normalize_online(True), True)
        self.assertIs(monitor.normalize_online(False), False)

    def test_string_and_int_coercion(self) -> None:
        self.assertIs(monitor.normalize_online("false"), False)
        self.assertIs(monitor.normalize_online("FALSE"), False)
        self.assertIs(monitor.normalize_online("true"), True)
        self.assertIs(monitor.normalize_online(0), False)
        self.assertIs(monitor.normalize_online(1), True)

    def test_unknown_stays_none(self) -> None:
        self.assertIsNone(monitor.normalize_online(None))
        self.assertIsNone(monitor.normalize_online("maybe"))
        self.assertIsNone(monitor.normalize_online(2))


class OnlineFlipNotifyTests(unittest.TestCase):
    def test_true_to_false_is_discord_worthy(self) -> None:
        changes = [("online", True, False)]
        worthy = monitor.discord_worthy_changes(changes, token_jump_gold=10000)
        self.assertEqual(worthy, [("online", True, False)])
        self.assertTrue(monitor.is_online_flip(True, False))

    def test_false_to_true_is_discord_worthy(self) -> None:
        changes = [("online", False, True)]
        worthy = monitor.discord_worthy_changes(changes, token_jump_gold=10000)
        self.assertEqual(worthy, [("online", False, True)])
        self.assertTrue(monitor.is_online_flip(False, True))

    def test_string_false_flip_from_bool_true(self) -> None:
        # Blizzard UI treats some sibling fields as the strings "true"/"false".
        self.assertTrue(monitor.is_online_flip(True, "false"))
        worthy = monitor.discord_worthy_changes(
            [("online", True, "false")],
            token_jump_gold=10000,
        )
        self.assertEqual(worthy, [("online", True, "false")])

    def test_population_noise_ignored(self) -> None:
        changes = [("population", "Low", "Medium"), ("online", True, True)]
        worthy = monitor.discord_worthy_changes(changes, token_jump_gold=10000)
        self.assertEqual(worthy, [])

    def test_down_embed_uses_red(self) -> None:
        when = datetime(2026, 12, 9, 15, 5, tzinfo=timezone.utc)
        embed = monitor.build_change_embed(
            "Draenor",
            [("online", True, False)],
            when,
        )
        self.assertEqual(embed["color"], monitor.COLOR_DOWN)
        self.assertIn("🔴 DOWN", embed["fields"][0]["value"])

    def test_up_embed_uses_green(self) -> None:
        when = datetime(2026, 12, 9, 17, 20, tzinfo=timezone.utc)
        embed = monitor.build_change_embed(
            "Draenor",
            [("online", False, True)],
            when,
        )
        self.assertEqual(embed["color"], monitor.COLOR_UP)
        self.assertIn("🟢 UP", embed["fields"][0]["value"])


class TokenReportDoesNotSwallowOfflineTests(unittest.TestCase):
    def test_force_token_report_posts_offline_flip(self) -> None:
        realm = {
            "name": "Draenor",
            "slug": "draenor",
            "category": "United States",
            "locale": "en-US",
            "timezone": "PST",
            "online": False,
            "type": {"name": "Normal", "enum": "NORMAL"},
            "population": None,
            "realmLockStatus": None,
        }
        posted: list[dict] = []

        def fake_post(url: str, *, embeds=None, content=None) -> None:  # noqa: ANN001
            posted.append({"url": url, "embeds": embeds, "content": content})

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "updated_at": "2026-12-09T14:00:00+00:00",
                        "snapshot": {
                            "realm": "Draenor",
                            "online": True,
                            "token_gold": 300000,
                            "type": "Normal",
                            "population": "Low",
                        },
                    }
                ),
                encoding="utf-8",
            )
            with (
                patch.object(monitor, "fetch_realm", return_value=realm),
                patch.object(monitor, "fetch_token", return_value=300000),
                patch.object(monitor, "post_discord", side_effect=fake_post),
            ):
                rc = monitor.poll_once(
                    state_path,
                    "https://discord.example/webhook",
                    notify_on_first=False,
                    token_jump_gold=10000,
                    force_token_report=True,
                )
            self.assertEqual(rc, 0)
            self.assertEqual(len(posted), 1)
            embeds = posted[0]["embeds"] or []
            self.assertEqual(len(embeds), 2)
            self.assertIn("Realm Update", embeds[0]["title"])
            self.assertEqual(embeds[0]["color"], monitor.COLOR_DOWN)
            self.assertEqual(embeds[1]["title"], "WoW Token Report — US")
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertIs(saved["snapshot"]["online"], False)


class SnapshotNormalizationTests(unittest.TestCase):
    def test_snapshot_normalizes_string_online(self) -> None:
        snap = monitor.snapshot_from_realm(
            {
                "name": "Draenor",
                "slug": "draenor",
                "category": "United States",
                "online": "false",
                "type": {},
                "population": {},
                "realmLockStatus": {},
            },
            token=123,
        )
        self.assertIs(snap["online"], False)


if __name__ == "__main__":
    raise SystemExit(unittest.main(verbosity=2))

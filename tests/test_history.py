"""Tests for HistoryStore persistence and cooldown logic."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from cs_project_radar.history import HistoryStore
from cs_project_radar.models import Repository


def _repo(repo_id: int, full_name: str, stars: int = 500) -> Repository:
    return Repository(
        repo_id=repo_id,
        full_name=full_name,
        html_url=f"https://github.com/{full_name}",
        description="Test repo",
        stargazers_count=stars,
        forks_count=20,
        language="Rust",
        topics=("database",),
        matched_topics=("database",),
        pushed_at="2026-11-25T00:00:00Z",
        created_at="2026-01-01T00:00:00Z",
    )


class TestHistoryStore(unittest.TestCase):
    def test_missing_file_and_round_trip_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            history_path = Path(tmpdir) / "nested" / "posted_history.json"
            store = HistoryStore.load(history_path)
            self.assertEqual(store.entries, {})

            now = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)
            r1 = _repo(101, "org/alpha", stars=1200)
            store.record_posted([r1], now=now)
            store.save()

            reloaded = HistoryStore.load(history_path)
            self.assertIn("org/alpha", reloaded.entries)
            self.assertEqual(reloaded.entries["org/alpha"].repo_id, 101)
            self.assertEqual(reloaded.entries["org/alpha"].stars_at_post, 1200)

    def test_cooldown_window_and_permanent_dedup_and_rename_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            history_path = Path(tmpdir) / "posted_history.json"
            store = HistoryStore.load(history_path)
            posted_at = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
            r1 = _repo(42, "org/old-name")
            store.record_posted([r1], now=posted_at)

            # Same repo renamed (same repo_id, new full_name) within 30-day cooldown
            renamed = _repo(42, "org/new-name")
            fresh = _repo(99, "org/fresh")
            within_cooldown = posted_at + timedelta(days=10)
            self.assertEqual(
                [r.full_name for r in store.filter_unposted([renamed, fresh], now=within_cooldown, cooldown_days=30)],
                ["org/fresh"],
            )

            # Expired cooldown -> eligible again
            after_cooldown = posted_at + timedelta(days=31)
            self.assertEqual(
                [r.full_name for r in store.filter_unposted([renamed, fresh], now=after_cooldown, cooldown_days=30)],
                ["org/new-name", "org/fresh"],
            )

            # Permanent dedup (cooldown_days=0) -> still blocked even far in the future
            self.assertEqual(
                [r.full_name for r in store.filter_unposted([renamed, fresh], now=after_cooldown, cooldown_days=0)],
                ["org/fresh"],
            )

    def test_general_and_topics_scopes_are_isolated_and_persisted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            history_path = Path(tmpdir) / "posted_history.json"
            store = HistoryStore.load(history_path)
            now = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)
            r1 = _repo(1, "org/top-one", stars=5000)

            store.record_posted([r1], now=now, scope="topics")
            self.assertEqual(
                store.filter_unposted([r1], now=now, cooldown_days=30, scope="topics"),
                [],
            )
            self.assertEqual(
                store.filter_unposted([r1], now=now, cooldown_days=30, scope="general"),
                [r1],
            )

            store.record_posted([r1], now=now, scope="general")
            store.save()

            reloaded = HistoryStore.load(history_path)
            self.assertIn("org/top-one", reloaded.entries)
            self.assertIn("org/top-one", reloaded.general_entries)
            with self.assertRaises(ValueError):
                reloaded.filter_unposted([r1], now=now, cooldown_days=30, scope="unknown")

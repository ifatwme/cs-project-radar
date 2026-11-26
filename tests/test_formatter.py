"""Tests for Telegram HTML digest formatting."""

from __future__ import annotations

from datetime import datetime, timezone
import unittest

from cs_project_radar.formatter import (
    format_digest,
    format_stars,
    format_topic_digest,
    format_velocity,
    truncate_description,
)
from cs_project_radar.models import Repository, TopicSpec


def _make_repo(idx: int, *, desc: str = "Fast & <safe> engine", stars: int = 1500) -> Repository:
    return Repository(
        repo_id=idx,
        full_name=f"org/project-{idx}",
        html_url=f"https://github.com/org/project-{idx}",
        description=desc,
        stargazers_count=stars,
        forks_count=50,
        language="C++" if idx % 2 == 0 else "Rust",
        topics=("llm", "compilers"),
        matched_topics=("llm",),
        pushed_at="2026-11-25T00:00:00Z",
        created_at="2026-01-01T00:00:00Z",
    )


class TestFormatter(unittest.TestCase):
    def test_format_stars_and_truncate_description(self) -> None:
        self.assertEqual(format_stars(999), "999")
        self.assertEqual(format_stars(1200), "1.2k")
        self.assertEqual(format_stars(15000), "15k")
        self.assertEqual(format_stars(1200000), "1.2M")
        self.assertEqual(format_velocity(4.25), "4.2/d")
        self.assertEqual(format_velocity(85.4), "85/d")
        self.assertEqual(format_velocity(1250.0), "1.2k/d")

        self.assertEqual(truncate_description("   \n  "), "No description provided.")
        self.assertEqual(truncate_description("hello\nworld   test", max_chars=50), "hello world test")
        truncated = truncate_description("alpha beta gamma delta epsilon", max_chars=18)
        self.assertTrue(truncated.endswith("…"))
        self.assertLessEqual(len(truncated), 18)

    def test_format_digest_escapes_html_and_fits_single_message_for_top_10(self) -> None:
        repos = [_make_repo(i, stars=10000 - i * 100) for i in range(1, 11)]
        now = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)
        messages = format_digest(repos, topics=("llm", "database"), generated_at=now)

        self.assertEqual(len(messages), 1)
        msg = messages[0]
        self.assertLessEqual(len(msg), 4000)
        self.assertIn("Top 10 GitHub Repos", msg)
        self.assertIn("Newly created &amp; hyped", msg)
        self.assertIn("🔥", msg)
        self.assertIn("📅 2026-01-01", msg)
        self.assertIn("Fast &amp; &lt;safe&gt; engine", msg)
        self.assertIn('<a href="https://github.com/org/project-1">org/project-1</a>', msg)

    def test_format_topic_digest_header_and_splitting(self) -> None:
        repos = [_make_repo(i, stars=5000 - i) for i in range(1, 11)]
        now = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)
        topic = TopicSpec(slug="distributed-systems", label="Distributed Systems")

        messages = format_topic_digest(repos, topic=topic, generated_at=now)
        self.assertEqual(len(messages), 1)
        self.assertIn("📡 Distributed Systems — Top 10 GitHub Repos", messages[0])
        self.assertIn("#distributed-systems", messages[0])

        long_desc = "Distributed consensus research system " * 8
        long_repos = [_make_repo(i, desc=long_desc, stars=5000 - i) for i in range(1, 11)]
        split_messages = format_topic_digest(
            long_repos,
            topic=topic,
            generated_at=now,
            max_message_length=900,
        )
        self.assertGreater(len(split_messages), 1)
        for idx, msg in enumerate(split_messages, start=1):
            self.assertLessEqual(len(msg), 900)
            self.assertIn(f"(Part {idx}/{len(split_messages)})", msg)

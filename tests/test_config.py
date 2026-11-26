"""Tests for configuration and dotenv loading."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cs_project_radar.config import build_config, load_dotenv, load_topics_file
from cs_project_radar.models import TopicSpec


class TestConfig(unittest.TestCase):
    def test_load_dotenv_parses_quotes_comments_and_respects_existing_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = Path(tmpdir) / ".env"
            env_path.write_text(
                "\n".join(
                    [
                        "# comment",
                        "TELEGRAM_BOT_TOKEN='secret-token'",
                        'export TELEGRAM_CHAT_ID="-100123456"',
                        "GITHUB_TOKEN=ghp_abc123",
                        "EXISTING_KEY=from_file",
                    ]
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"EXISTING_KEY": "from_env"}, clear=True):
                parsed = load_dotenv(env_path)
                self.assertEqual(parsed["TELEGRAM_BOT_TOKEN"], "secret-token")
                self.assertEqual(os.environ["TELEGRAM_BOT_TOKEN"], "secret-token")
                self.assertEqual(os.environ["TELEGRAM_CHAT_ID"], "-100123456")
                self.assertEqual(os.environ["GITHUB_TOKEN"], "ghp_abc123")
                self.assertEqual(os.environ["EXISTING_KEY"], "from_env")

    def test_load_topics_file_supports_strings_and_objects(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            topics_path = Path(tmpdir) / "topics.json"
            topics_path.write_text(
                json.dumps(
                    {
                        "topics": [
                            " llm ",
                            {
                                "slug": "database",
                                "label": "Databases",
                                "thread_id": 17,
                                "query_topics": ["database", "sql-engine"],
                            },
                            "llm",
                            {"slug": "operating-system"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                load_topics_file(topics_path),
                [
                    TopicSpec(slug="llm", label="LLM"),
                    TopicSpec(
                        slug="database",
                        label="Databases",
                        thread_id=17,
                        query_topics=("database", "sql-engine"),
                    ),
                    TopicSpec(slug="operating-system", label="Operating System"),
                ],
            )

    def test_topic_filter_and_hands_on_only_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            topics_path = tmp / "topics.json"
            topics_path.write_text(
                json.dumps(
                    {
                        "topics": [
                            {"slug": "mlops", "label": "MLOps & Deep Learning", "query_topics": ["mlops", "deep-learning"]},
                            {"slug": "robotics", "label": "Robotics & Embodied AI"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"RADAR_HANDS_ON_ONLY": "false"}, clear=True):
                cfg = build_config(
                    env_file=None,
                    topics_file=topics_path,
                    topic_filter=["mlops"],
                )
                self.assertEqual(len(cfg.topics), 1)
                self.assertEqual(cfg.topics[0].label, "MLOps & Deep Learning")
                self.assertEqual(cfg.topics[0].effective_query_topics, ("mlops", "deep-learning"))
                self.assertFalse(cfg.hands_on_only)

                with self.assertRaises(ValueError):
                    build_config(env_file=None, topics_file=topics_path, topic_filter=["nonexistent"])

    def test_build_config_precedence_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            topics_path = tmp / "topics.json"
            topics_path.write_text(
                json.dumps({"topics": [{"slug": "compilers", "label": "Compilers"}]}),
                encoding="utf-8",
            )
            env_path = tmp / ".env"
            env_path.write_text(
                "RADAR_TOP_N=5\nRADAR_GENERAL_TOP_N=25\nRADAR_TOPICS=llm,algorithms\n",
                encoding="utf-8",
            )

            with patch.dict(os.environ, {}, clear=True):
                cfg = build_config(
                    env_file=env_path,
                    topics_file=topics_path,
                    cli_topics=["distributed-systems"],
                    top_n=10,
                )
                self.assertEqual(
                    cfg.topics,
                    (TopicSpec(slug="distributed-systems", label="Distributed Systems"),),
                )
                self.assertEqual(cfg.top_n, 10)
                self.assertEqual(cfg.general_top_n, 25)
                self.assertEqual(cfg.lookback_days, 0)
                self.assertEqual(cfg.created_within_days, 30)
                self.assertEqual(cfg.fallback_created_days, 90)
                self.assertEqual(cfg.min_stars, 10)
                self.assertEqual(cfg.sort_by, "hype")
                self.assertTrue(cfg.per_topic_mode)

            with patch.dict(os.environ, {}, clear=True):
                cfg_from_env = build_config(env_file=env_path, topics_file=topics_path)
                self.assertEqual(
                    cfg_from_env.topics,
                    (
                        TopicSpec(slug="llm", label="LLM"),
                        TopicSpec(slug="algorithms", label="Algorithms"),
                    ),
                )
                self.assertEqual(cfg_from_env.top_n, 5)
                self.assertEqual(cfg_from_env.general_top_n, 25)

            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ValueError):
                    build_config(env_file=None, topics_file=topics_path, top_n=0)
                with self.assertRaises(ValueError):
                    build_config(env_file=None, topics_file=topics_path, general_top_n=-1)
                with self.assertRaises(ValueError):
                    build_config(env_file=None, topics_file=topics_path, fallback_created_days=-1)
                with self.assertRaises(ValueError):
                    build_config(env_file=None, topics_file=topics_path, sort_by="invalid")
                with self.assertRaises(ValueError):
                    build_config(env_file=None, topics_file=topics_path, min_stars=-1)

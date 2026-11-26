"""End-to-end CLI orchestration tests."""

from __future__ import annotations

from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cs_project_radar.cli import main, run_radar
from cs_project_radar.forum_topics import ForumTopicStore
from cs_project_radar.history import HistoryStore
from cs_project_radar.models import RadarConfig, Repository, TopicSpec
from cs_project_radar.telegram_client import TelegramAPIError


def _repo(idx: int, stars: int, topic: str = "llm") -> Repository:
    return Repository(
        repo_id=idx,
        full_name=f"org/repo-{idx}",
        html_url=f"https://github.com/org/repo-{idx}",
        description=f"Repo {idx}",
        stargazers_count=stars,
        forks_count=10,
        language="Python",
        topics=(topic,),
        matched_topics=(topic,),
        pushed_at="2026-11-25T00:00:00Z",
        created_at="2026-01-01T00:00:00Z",
    )


class _StubGitHubClient:
    def __init__(
        self,
        repos: list[Repository] | None = None,
        by_topic: dict[str, list[Repository]] | None = None,
    ) -> None:
        self.repos = repos or []
        self.by_topic = by_topic or {}

    def fetch_top_repositories(self, *args, **kwargs) -> list[Repository]:
        return list(self.repos)

    def fetch_repositories_by_topic(self, topics, *args, **kwargs) -> dict[str, list[Repository]]:
        if self.by_topic:
            return {t: list(self.by_topic.get(t, [])) for t in topics}
        return {t: list(self.repos) for t in topics}


class _StubTelegramClient:
    def __init__(
        self,
        *,
        chat_id: str = "-100123",
        should_fail: bool = False,
        fail_stale_once_for_thread: int | None = None,
    ) -> None:
        self.chat_id = chat_id
        self.should_fail = should_fail
        self.fail_stale_once_for_thread = fail_stale_once_for_thread
        self.created_topics: list[str] = []
        self.sent_calls: list[tuple[int | None, list[str]]] = []
        self._next_thread_id = 100

    def create_forum_topic(self, name: str) -> int:
        self.created_topics.append(name)
        self._next_thread_id += 1
        return self._next_thread_id

    def send_digest(self, messages, *, message_thread_id: int | None = None):
        if self.should_fail:
            raise TelegramAPIError("Simulated send failure")
        if (
            self.fail_stale_once_for_thread is not None
            and message_thread_id == self.fail_stale_once_for_thread
        ):
            self.fail_stale_once_for_thread = None
            raise TelegramAPIError("Telegram API sendMessage HTTP 400: Bad Request: message thread not found")
        self.sent_calls.append((message_thread_id, list(messages)))
        return [{"ok": True}]


class TestCLI(unittest.TestCase):
    def test_combined_dry_run_does_not_call_telegram_or_save_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            history_path = Path(tmpdir) / "posted_history.json"
            config = RadarConfig(
                topics=(TopicSpec("llm", "LLM"),),
                top_n=2,
                history_path=history_path,
                per_topic_mode=False,
                dry_run=True,
            )
            gh = _StubGitHubClient(repos=[_repo(1, 500), _repo(2, 400), _repo(3, 300)])
            tg = _StubTelegramClient()
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = run_radar(
                    config,
                    github_client=gh,
                    telegram_client=tg,
                    now=datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc),
                    sleep_fn=lambda _: None,
                )
            self.assertEqual(rc, 0)
            self.assertEqual(tg.sent_calls, [])
            self.assertFalse(history_path.exists())
            output = buf.getvalue()
            self.assertIn("org/repo-1", output)
            self.assertIn("org/repo-2", output)
            self.assertNotIn("org/repo-3", output)

    def test_per_topic_live_creates_forum_topics_dedups_across_topics_and_saves_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            history_path = tmp / "posted_history.json"
            forum_path = tmp / "forum_topics.json"
            config = RadarConfig(
                topics=(
                    TopicSpec("llm", "LLM"),
                    TopicSpec("database", "Databases"),
                ),
                top_n=2,
                history_path=history_path,
                forum_topics_path=forum_path,
                per_topic_mode=True,
                dry_run=False,
                telegram_bot_token="tok",
                telegram_chat_id="-100123",
                inter_topic_delay=0.0,
            )
            shared = _repo(1, 900, topic="llm")
            llm_only = _repo(2, 800, topic="llm")
            db_only_1 = _repo(3, 700, topic="database")
            db_only_2 = _repo(4, 600, topic="database")

            gh = _StubGitHubClient(
                by_topic={
                    "llm": [shared, llm_only],
                    "database": [shared, db_only_1, db_only_2],
                }
            )
            tg = _StubTelegramClient(chat_id="-100123")
            now = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)

            rc = run_radar(
                config,
                github_client=gh,
                telegram_client=tg,
                now=now,
                sleep_fn=lambda _: None,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(tg.created_topics, ["LLM", "Databases"])
            self.assertEqual(len(tg.sent_calls), 2)
            # Topic 1 (thread 101): shared + llm_only
            self.assertEqual(tg.sent_calls[0][0], 101)
            self.assertIn("org/repo-1", tg.sent_calls[0][1][0])
            self.assertIn("org/repo-2", tg.sent_calls[0][1][0])
            # Topic 2 (thread 102): shared is excluded so db_only_1 + db_only_2 are sent
            self.assertEqual(tg.sent_calls[1][0], 102)
            self.assertNotIn("org/repo-1", tg.sent_calls[1][1][0])
            self.assertIn("org/repo-3", tg.sent_calls[1][1][0])
            self.assertIn("org/repo-4", tg.sent_calls[1][1][0])

            forum_store = ForumTopicStore.load(forum_path)
            self.assertEqual(forum_store.threads, {"database": 102, "llm": 101})

            history_store = HistoryStore.load(history_path)
            self.assertEqual(
                set(history_store.entries.keys()),
                {"org/repo-1", "org/repo-2", "org/repo-3", "org/repo-4"},
            )

    def test_stale_thread_is_recreated_and_retried(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            history_path = tmp / "posted_history.json"
            forum_path = tmp / "forum_topics.json"
            seed = ForumTopicStore(forum_path, chat_id="-100123", threads={"llm": 55})
            seed.save()

            config = RadarConfig(
                topics=(TopicSpec("llm", "LLM"),),
                top_n=1,
                history_path=history_path,
                forum_topics_path=forum_path,
                per_topic_mode=True,
                telegram_bot_token="tok",
                telegram_chat_id="-100123",
                inter_topic_delay=0.0,
            )
            gh = _StubGitHubClient(by_topic={"llm": [_repo(1, 500)]})
            tg = _StubTelegramClient(chat_id="-100123", fail_stale_once_for_thread=55)

            rc = run_radar(config, github_client=gh, telegram_client=tg, sleep_fn=lambda _: None)
            self.assertEqual(rc, 0)
            self.assertEqual(tg.created_topics, ["LLM"])
            self.assertEqual(tg.sent_calls[0][0], 101)
            self.assertEqual(ForumTopicStore.load(forum_path).threads["llm"], 101)

    def test_failed_telegram_send_does_not_update_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            history_path = tmp / "posted_history.json"
            forum_path = tmp / "forum_topics.json"
            config = RadarConfig(
                topics=(TopicSpec("llm", "LLM", thread_id=77),),
                top_n=2,
                history_path=history_path,
                forum_topics_path=forum_path,
                per_topic_mode=True,
                dry_run=False,
                telegram_bot_token="tok",
                telegram_chat_id="-100123",
            )
            gh = _StubGitHubClient(by_topic={"llm": [_repo(1, 500)]})
            tg = _StubTelegramClient(should_fail=True)

            with self.assertRaises(TelegramAPIError):
                run_radar(config, github_client=gh, telegram_client=tg, sleep_fn=lambda _: None)
            self.assertFalse(history_path.exists())

    def test_missing_telegram_credentials_returns_exit_code_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            mock_path = tmp / "mock.json"
            mock_path.write_text(
                json.dumps(
                    {
                        "items": [
                            {
                                "id": 1,
                                "full_name": "org/repo-1",
                                "html_url": "https://github.com/org/repo-1",
                                "description": "Test",
                                "stargazers_count": 500,
                                "forks_count": 10,
                                "language": "Python",
                                "topics": ["llm"],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                rc = main(
                    [
                        "--mock-input",
                        str(mock_path),
                        "--env-file",
                        str(tmp / "missing.env"),
                        "--history-file",
                        str(tmp / "history.json"),
                        "--forum-topics-file",
                        str(tmp / "forum_topics.json"),
                        "--topics",
                        "llm",
                    ]
                )
            self.assertEqual(rc, 2)

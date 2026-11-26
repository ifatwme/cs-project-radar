"""Tests for ForumTopicStore persistence and thread resolution."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from cs_project_radar.forum_topics import ForumTopicStore
from cs_project_radar.models import TopicSpec


class TestForumTopicStore(unittest.TestCase):
    def test_load_missing_set_save_and_explicit_thread_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = Path(tmpdir) / "nested" / "forum_topics.json"
            store = ForumTopicStore.load(store_path)
            self.assertEqual(store.threads, {})

            llm = TopicSpec(slug="llm", label="LLM")
            self.assertIsNone(store.get_thread_id(llm, "-1001"))

            store.set_thread_id("llm", 42, "-1001")
            store.save()

            reloaded = ForumTopicStore.load(store_path)
            self.assertEqual(reloaded.chat_id, "-1001")
            self.assertEqual(reloaded.get_thread_id(llm, "-1001"), 42)

            explicit = TopicSpec(slug="llm", label="LLM", thread_id=999)
            self.assertEqual(reloaded.get_thread_id(explicit, "-1001"), 999)

    def test_chat_switch_resets_threads_and_clear_removes_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = Path(tmpdir) / "forum_topics.json"
            store = ForumTopicStore.load(store_path)
            store.set_thread_id("llm", 10, "-1001")
            store.set_thread_id("database", 20, "-1001")

            # Switching to a different chat should not reuse old chat thread IDs
            llm = TopicSpec(slug="llm", label="LLM")
            self.assertIsNone(store.get_thread_id(llm, "-1002"))

            store.set_thread_id("llm", 101, "-1002")
            self.assertEqual(store.threads, {"llm": 101})

            store.clear_thread_id("llm")
            self.assertIsNone(store.get_thread_id(llm, "-1002"))

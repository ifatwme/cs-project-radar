"""Persistence for Telegram forum topic thread mappings."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from .models import TopicSpec


class ForumTopicStore:
    """JSON-backed mapping between GitHub topic slugs and Telegram message_thread_id."""

    def __init__(
        self,
        path: Path,
        *,
        chat_id: str = "",
        threads: dict[str, int] | None = None,
    ) -> None:
        self.path = path
        self.chat_id = chat_id
        self.threads: dict[str, int] = threads or {}

    @classmethod
    def load(cls, path: Path) -> ForumTopicStore:
        """Load forum topic thread mappings from disk, or return an empty store if missing."""
        if not path.exists():
            return cls(path=path)

        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Forum topics file {path} must contain a JSON object.")

        chat_id = str(raw.get("chat_id") or "")
        raw_threads = raw.get("threads") or {}
        if not isinstance(raw_threads, dict):
            raise ValueError(f"Forum topics file {path} 'threads' must be a JSON object.")

        threads = {str(k).strip(): int(v) for k, v in raw_threads.items() if str(k).strip()}
        return cls(path=path, chat_id=chat_id, threads=threads)

    def get_thread_id(self, topic: TopicSpec, chat_id: str) -> int | None:
        """Return explicit topic thread_id or persisted thread_id for this chat."""
        if topic.thread_id is not None:
            return topic.thread_id
        if self.chat_id in ("", chat_id):
            return self.threads.get(topic.slug)
        return None

    def set_thread_id(self, slug: str, thread_id: int, chat_id: str) -> None:
        """Record a Telegram message_thread_id for a topic slug and chat."""
        if self.chat_id and self.chat_id != chat_id:
            self.threads.clear()
        self.chat_id = chat_id
        self.threads[slug] = int(thread_id)

    def clear_thread_id(self, slug: str) -> None:
        """Remove a stale thread mapping for a topic slug."""
        self.threads.pop(slug, None)

    def save(self) -> None:
        """Atomically persist the forum topic thread mapping to disk."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "chat_id": self.chat_id,
            "threads": dict(sorted(self.threads.items())),
        }
        serialized = json.dumps(payload, indent=2, sort_keys=False) + "\n"
        fd, tmp_path = tempfile.mkstemp(
            dir=str(self.path.parent),
            prefix=".forum_topics_",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(serialized)
            os.replace(tmp_path, self.path)
        except Exception:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

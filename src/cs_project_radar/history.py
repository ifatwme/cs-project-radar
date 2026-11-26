"""History store for avoiding duplicate repository posts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Sequence

from .models import PostedEntry, Repository


def _parse_iso_utc(raw: str) -> datetime:
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class HistoryStore:
    """JSON-backed persistence for previously posted repositories."""

    def __init__(self, path: Path, entries: dict[str, PostedEntry] | None = None) -> None:
        self.path = path
        self.entries: dict[str, PostedEntry] = entries or {}
        self._by_repo_id: dict[int, PostedEntry] = {
            entry.repo_id: entry for entry in self.entries.values()
        }

    @classmethod
    def load(cls, path: Path) -> HistoryStore:
        """Load history from disk, returning an empty store if the file does not exist."""
        if not path.exists():
            return cls(path=path)

        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"History file {path} must contain a JSON object.")
        raw_entries = raw.get("entries", {})
        if not isinstance(raw_entries, dict):
            raise ValueError(f"History file {path} 'entries' must be a JSON object.")

        entries: dict[str, PostedEntry] = {}
        for key, item in raw_entries.items():
            entry = PostedEntry(
                repo_id=int(item["repo_id"]),
                full_name=str(item["full_name"]),
                html_url=str(item["html_url"]),
                posted_at=str(item["posted_at"]),
                stars_at_post=int(item.get("stars_at_post") or 0),
            )
            entries[str(key).lower()] = entry
        return cls(path=path, entries=entries)

    def _find_entry(self, repo: Repository) -> PostedEntry | None:
        if repo.repo_id in self._by_repo_id:
            return self._by_repo_id[repo.repo_id]
        return self.entries.get(repo.full_name.lower())

    def is_blocked(
        self,
        repo: Repository,
        *,
        now: datetime,
        cooldown_days: int,
    ) -> bool:
        """Return True if the repository was posted within the cooldown window."""
        entry = self._find_entry(repo)
        if entry is None:
            return False
        if cooldown_days == 0:
            return True
        posted_at = _parse_iso_utc(entry.posted_at)
        current = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
        return (current - posted_at) < timedelta(days=cooldown_days)

    def filter_unposted(
        self,
        repos: Sequence[Repository],
        *,
        now: datetime,
        cooldown_days: int,
    ) -> list[Repository]:
        """Return repositories eligible to be posted given the cooldown window."""
        return [
            repo
            for repo in repos
            if not self.is_blocked(repo, now=now, cooldown_days=cooldown_days)
        ]

    def record_posted(self, repos: Sequence[Repository], *, now: datetime) -> None:
        """Record newly posted repositories into the in-memory store."""
        current = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
        timestamp = current.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        for repo in repos:
            key = repo.full_name.lower()
            old_entry = self._by_repo_id.get(repo.repo_id)
            if old_entry is not None:
                self.entries.pop(old_entry.full_name.lower(), None)

            entry = PostedEntry(
                repo_id=repo.repo_id,
                full_name=repo.full_name,
                html_url=repo.html_url,
                posted_at=timestamp,
                stars_at_post=repo.stargazers_count,
            )
            self.entries[key] = entry
            self._by_repo_id[repo.repo_id] = entry

    def save(self) -> None:
        """Atomically persist the history store to disk."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "entries": {
                key: {
                    "repo_id": entry.repo_id,
                    "full_name": entry.full_name,
                    "html_url": entry.html_url,
                    "posted_at": entry.posted_at,
                    "stars_at_post": entry.stars_at_post,
                }
                for key, entry in sorted(self.entries.items())
            },
        }
        serialized = json.dumps(payload, indent=2, sort_keys=False) + "\n"
        fd, tmp_path = tempfile.mkstemp(
            dir=str(self.path.parent),
            prefix=".posted_history_",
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

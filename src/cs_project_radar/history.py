"""History store for avoiding duplicate repository posts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Sequence

from .models import PostedEntry, Repository

VALID_SCOPES = ("topics", "general")


def _parse_iso_utc(raw: str) -> datetime:
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_entries(raw_entries: object, path: Path, field_name: str) -> dict[str, PostedEntry]:
    if not isinstance(raw_entries, dict):
        raise ValueError(f"History file {path} '{field_name}' must be a JSON object.")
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
    return entries


def _serialize_entries(entries: dict[str, PostedEntry]) -> dict[str, dict[str, object]]:
    return {
        key: {
            "repo_id": entry.repo_id,
            "full_name": entry.full_name,
            "html_url": entry.html_url,
            "posted_at": entry.posted_at,
            "stars_at_post": entry.stars_at_post,
        }
        for key, entry in sorted(entries.items())
    }


class HistoryStore:
    """JSON-backed persistence for previously posted repositories across topics and General."""

    def __init__(
        self,
        path: Path,
        entries: dict[str, PostedEntry] | None = None,
        general_entries: dict[str, PostedEntry] | None = None,
    ) -> None:
        self.path = path
        self.entries: dict[str, PostedEntry] = entries or {}
        self.general_entries: dict[str, PostedEntry] = general_entries or {}
        self._by_repo_id: dict[int, PostedEntry] = {
            entry.repo_id: entry for entry in self.entries.values()
        }
        self._general_by_repo_id: dict[int, PostedEntry] = {
            entry.repo_id: entry for entry in self.general_entries.values()
        }

    @classmethod
    def load(cls, path: Path) -> HistoryStore:
        """Load history from disk, returning an empty store if the file does not exist."""
        if not path.exists():
            return cls(path=path)

        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"History file {path} must contain a JSON object.")

        entries = _parse_entries(raw.get("entries", {}), path, "entries")
        general_entries = _parse_entries(raw.get("general_entries", {}), path, "general_entries")
        return cls(path=path, entries=entries, general_entries=general_entries)

    def _scope_maps(self, scope: str) -> tuple[dict[str, PostedEntry], dict[int, PostedEntry]]:
        if scope == "topics":
            return self.entries, self._by_repo_id
        if scope == "general":
            return self.general_entries, self._general_by_repo_id
        raise ValueError(f"Unknown history scope {scope!r}; expected one of {VALID_SCOPES}.")

    def _find_entry(self, repo: Repository, *, scope: str = "topics") -> PostedEntry | None:
        entries, by_id = self._scope_maps(scope)
        if repo.repo_id in by_id:
            return by_id[repo.repo_id]
        return entries.get(repo.full_name.lower())

    def is_blocked(
        self,
        repo: Repository,
        *,
        now: datetime,
        cooldown_days: int,
        scope: str = "topics",
    ) -> bool:
        """Return True if the repository was posted in this scope within the cooldown window."""
        entry = self._find_entry(repo, scope=scope)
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
        scope: str = "topics",
    ) -> list[Repository]:
        """Return repositories eligible to be posted in the given scope."""
        return [
            repo
            for repo in repos
            if not self.is_blocked(repo, now=now, cooldown_days=cooldown_days, scope=scope)
        ]

    def record_posted(
        self,
        repos: Sequence[Repository],
        *,
        now: datetime,
        scope: str = "topics",
    ) -> None:
        """Record newly posted repositories into the specified scope."""
        entries, by_id = self._scope_maps(scope)
        current = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
        timestamp = current.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        for repo in repos:
            key = repo.full_name.lower()
            old_entry = by_id.get(repo.repo_id)
            if old_entry is not None:
                entries.pop(old_entry.full_name.lower(), None)

            entry = PostedEntry(
                repo_id=repo.repo_id,
                full_name=repo.full_name,
                html_url=repo.html_url,
                posted_at=timestamp,
                stars_at_post=repo.stargazers_count,
            )
            entries[key] = entry
            by_id[repo.repo_id] = entry

    def save(self) -> None:
        """Atomically persist the history store to disk."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "entries": _serialize_entries(self.entries),
            "general_entries": _serialize_entries(self.general_entries),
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

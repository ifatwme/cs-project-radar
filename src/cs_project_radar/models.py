"""Data models for CS Project Radar."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TopicSpec:
    """Configuration for a single CS GitHub topic and its optional Telegram forum thread."""

    slug: str
    label: str
    thread_id: int | None = None
    query_topics: tuple[str, ...] = ()

    @property
    def effective_query_topics(self) -> tuple[str, ...]:
        """GitHub topic tags to query for this topic."""
        return self.query_topics or (self.slug,)


@dataclass(frozen=True)
class Repository:
    """Normalized GitHub repository metadata."""

    repo_id: int
    full_name: str
    html_url: str
    description: str
    stargazers_count: int
    forks_count: int
    language: str | None
    topics: tuple[str, ...]
    matched_topics: tuple[str, ...]
    pushed_at: str
    created_at: str
    is_fork: bool = False
    archived: bool = False

    @classmethod
    def from_github_item(
        cls,
        item: dict[str, Any],
        matched_topic: str | None = None,
    ) -> Repository:
        """Build a Repository instance from a GitHub Search API item."""
        raw_topics = item.get("topics") or []
        topics = tuple(str(t).strip() for t in raw_topics if str(t).strip())
        matched = (matched_topic,) if matched_topic else ()
        return cls(
            repo_id=int(item["id"]),
            full_name=str(item["full_name"]),
            html_url=str(item["html_url"]),
            description=str(item.get("description") or "").strip(),
            stargazers_count=int(item.get("stargazers_count") or 0),
            forks_count=int(item.get("forks_count") or 0),
            language=(str(item["language"]).strip() if item.get("language") else None),
            topics=topics,
            matched_topics=matched,
            pushed_at=str(item.get("pushed_at") or ""),
            created_at=str(item.get("created_at") or ""),
            is_fork=bool(item.get("fork", False)),
            archived=bool(item.get("archived", False)),
        )

    def with_matched_topics(self, matched_topics: tuple[str, ...]) -> Repository:
        """Return a copy of this Repository with updated matched_topics."""
        return Repository(
            repo_id=self.repo_id,
            full_name=self.full_name,
            html_url=self.html_url,
            description=self.description,
            stargazers_count=self.stargazers_count,
            forks_count=self.forks_count,
            language=self.language,
            topics=self.topics,
            matched_topics=matched_topics,
            pushed_at=self.pushed_at,
            created_at=self.created_at,
            is_fork=self.is_fork,
            archived=self.archived,
        )

    def created_date(self) -> str:
        """Return YYYY-MM-DD creation date if available."""
        return self.created_at[:10] if len(self.created_at) >= 10 else ""

    def stars_per_day(self, now: datetime) -> float:
        """Compute star velocity (stars gained per day since repository creation)."""
        if not self.created_at:
            return float(self.stargazers_count)
        try:
            created_dt = datetime.fromisoformat(self.created_at.replace("Z", "+00:00"))
        except ValueError:
            return float(self.stargazers_count)
        if created_dt.tzinfo is None:
            created_dt = created_dt.replace(tzinfo=timezone.utc)
        current = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
        age_days = max((current - created_dt).total_seconds() / 86400.0, 1.0)
        return self.stargazers_count / age_days


@dataclass(frozen=True)
class PostedEntry:
    """Historical record of a repository already posted to Telegram."""

    repo_id: int
    full_name: str
    html_url: str
    posted_at: str
    stars_at_post: int


@dataclass(frozen=True)
class RadarConfig:
    """Runtime configuration for CS Project Radar."""

    topics: tuple[TopicSpec, ...]
    top_n: int = 10
    lookback_days: int = 0
    created_within_days: int | None = 30
    fallback_created_days: int | None = 90
    min_stars: int = 10
    sort_by: str = "hype"
    per_topic_limit: int = 40
    cooldown_days: int = 30
    include_forks: bool = False
    hands_on_only: bool = True
    history_path: Path = Path("data/posted_history.json")
    use_history: bool = True
    per_topic_mode: bool = True
    general_top_n: int = 20
    general_only: bool = False
    forum_topics_path: Path = Path("data/forum_topics.json")
    auto_create_topics: bool = True
    inter_topic_delay: float = 1.5
    dry_run: bool = False
    github_token: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    title: str = "CS Project Radar"
    max_message_length: int = 4000
    description_max_chars: int = 140

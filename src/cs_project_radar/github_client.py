"""GitHub Search API client for CS Project Radar."""

from __future__ import annotations

from datetime import date
import json
import logging
from pathlib import Path
import time
from typing import Any, Callable, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .models import Repository

logger = logging.getLogger(__name__)

GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"


class GitHubAPIError(RuntimeError):
    """Raised when the GitHub API request fails."""


class GitHubRateLimitError(GitHubAPIError):
    """Raised when GitHub API rate limits prevent completing the query."""


def build_search_query(
    topic: str,
    *,
    since_date: date | None = None,
    created_since: date | None = None,
    min_stars: int = 100,
    include_forks: bool = False,
) -> str:
    """Construct a GitHub repository search query string for a topic."""
    parts = [f"topic:{topic.strip()}"]
    if since_date is not None:
        parts.append(f"pushed:>={since_date.isoformat()}")
    if created_since is not None:
        parts.append(f"created:>={created_since.isoformat()}")
    if min_stars > 0:
        parts.append(f"stars:>={min_stars}")
    parts.append("archived:false")
    parts.append("is:public")
    if not include_forks:
        parts.append("fork:false")
    return " ".join(parts)


class GitHubClient:
    """Client for querying top repositories from the GitHub Search API."""

    def __init__(
        self,
        *,
        token: str | None = None,
        timeout: float = 15.0,
        max_retries: int = 2,
        sleep_fn: Callable[[float], None] = time.sleep,
        urlopen_fn: Callable[..., Any] = urlopen,
    ) -> None:
        self.token = token
        self.timeout = timeout
        self.max_retries = max_retries
        self._sleep = sleep_fn
        self._urlopen = urlopen_fn

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "cs-project-radar/0.1.0",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def search_topic(
        self,
        topic: str,
        *,
        since_date: date | None = None,
        created_since: date | None = None,
        min_stars: int = 100,
        per_page: int = 30,
        include_forks: bool = False,
    ) -> list[Repository]:
        """Query GitHub Search API for a single topic sorted by stars descending."""
        query = build_search_query(
            topic,
            since_date=since_date,
            created_since=created_since,
            min_stars=min_stars,
            include_forks=include_forks,
        )
        params = urlencode(
            {
                "q": query,
                "sort": "stars",
                "order": "desc",
                "per_page": per_page,
            }
        )
        url = f"{GITHUB_SEARCH_URL}?{params}"

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            request = Request(url, headers=self._headers(), method="GET")
            try:
                with self._urlopen(request, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                items = payload.get("items") or []
                return [
                    Repository.from_github_item(item, matched_topic=topic)
                    for item in items
                ]
            except HTTPError as exc:
                body = ""
                try:
                    body = exc.read().decode("utf-8", errors="replace")
                except Exception:
                    pass
                headers = exc.headers or {}
                remaining = headers.get("X-RateLimit-Remaining")
                retry_after_raw = headers.get("Retry-After")
                is_rate_limit = exc.code == 429 or (
                    exc.code == 403 and (remaining == "0" or "rate limit" in body.lower())
                )
                if is_rate_limit:
                    retry_after = 0.0
                    if retry_after_raw:
                        try:
                            retry_after = float(retry_after_raw)
                        except ValueError:
                            retry_after = 0.0
                    if attempt < self.max_retries and 0 < retry_after <= 5.0:
                        self._sleep(retry_after)
                        continue
                    raise GitHubRateLimitError(
                        f"GitHub API rate limit reached on topic {topic!r} (HTTP {exc.code})."
                    ) from exc

                if 500 <= exc.code < 600 and attempt < self.max_retries:
                    last_error = exc
                    self._sleep(float(attempt + 1))
                    continue
                raise GitHubAPIError(
                    f"GitHub API returned HTTP {exc.code} for topic {topic!r}: {body[:200]}"
                ) from exc
            except URLError as exc:
                if attempt < self.max_retries:
                    last_error = exc
                    self._sleep(float(attempt + 1))
                    continue
                raise GitHubAPIError(
                    f"Network error querying GitHub API for topic {topic!r}: {exc.reason}"
                ) from exc

        raise GitHubAPIError(
            f"Failed to query GitHub API for topic {topic!r}: {last_error}"
        )

    def fetch_repositories_by_topic(
        self,
        topics: Sequence[str],
        *,
        since_date: date | None = None,
        created_since: date | None = None,
        min_stars: int = 100,
        per_topic_limit: int = 30,
        include_forks: bool = False,
    ) -> dict[str, list[Repository]]:
        """Fetch, filter, deduplicate, and rank repositories separately for each topic."""
        results: dict[str, list[Repository]] = {}
        succeeded_topics = 0

        for idx, topic in enumerate(topics):
            if idx > 0 and not self.token:
                self._sleep(0.4)
            try:
                repos = self.search_topic(
                    topic,
                    since_date=since_date,
                    created_since=created_since,
                    min_stars=min_stars,
                    per_page=per_topic_limit,
                    include_forks=include_forks,
                )
                succeeded_topics += 1
            except GitHubRateLimitError as exc:
                if succeeded_topics > 0:
                    logger.warning("%s Continuing with partial results.", exc)
                    break
                raise

            by_id: dict[int, Repository] = {}
            for repo in repos:
                if repo.archived:
                    continue
                if repo.is_fork and not include_forks:
                    continue
                by_id[repo.repo_id] = repo

            topic_repos = list(by_id.values())
            topic_repos.sort(
                key=lambda r: (-r.stargazers_count, -r.forks_count, r.full_name.lower())
            )
            results[topic] = topic_repos

        return results

    def fetch_top_repositories(
        self,
        topics: Sequence[str],
        *,
        since_date: date | None = None,
        created_since: date | None = None,
        min_stars: int = 100,
        per_topic_limit: int = 30,
        include_forks: bool = False,
    ) -> list[Repository]:
        """Fetch, deduplicate, and rank repositories combined across multiple CS topics."""
        by_topic = self.fetch_repositories_by_topic(
            topics,
            since_date=since_date,
            created_since=created_since,
            min_stars=min_stars,
            per_topic_limit=per_topic_limit,
            include_forks=include_forks,
        )

        by_id: dict[int, Repository] = {}
        matched_map: dict[int, list[str]] = {}
        for topic_repos in by_topic.values():
            for repo in topic_repos:
                bucket = matched_map.setdefault(repo.repo_id, [])
                for mt in repo.matched_topics:
                    if mt not in bucket:
                        bucket.append(mt)
                by_id[repo.repo_id] = repo

        merged = [
            repo.with_matched_topics(tuple(sorted(matched_map[repo.repo_id])))
            for repo in by_id.values()
        ]
        merged.sort(
            key=lambda r: (-r.stargazers_count, -r.forks_count, r.full_name.lower())
        )
        return merged


def load_repositories_from_file(path: Path) -> list[Repository]:
    """Load repositories from a local JSON file (for --mock-input dry runs)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        items = raw.get("items")
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError(f"Mock input file {path} must be a JSON list or object with 'items'.")

    if not isinstance(items, list):
        raise ValueError(f"Mock input file {path} 'items' must be a list.")

    repos: list[Repository] = []
    for item in items:
        matched_topic = item.get("matched_topic")
        if not matched_topic and item.get("topics"):
            matched_topic = str(item["topics"][0])
        repo = Repository.from_github_item(item, matched_topic=matched_topic)
        if not repo.archived:
            repos.append(repo)

    repos.sort(key=lambda r: (-r.stargazers_count, -r.forks_count, r.full_name.lower()))
    return repos

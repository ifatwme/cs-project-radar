"""GitHub Search API client for CS Project Radar."""

from __future__ import annotations

from datetime import date, datetime, timezone
import json
import logging
from pathlib import Path
import time
from typing import Any, Callable, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .models import Repository, TopicSpec

logger = logging.getLogger(__name__)

GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"

_NON_CODE_LANGUAGES = {"markdown", "tex", "roff", "text"}
_NON_CODE_NAME_SUBSTRINGS = (
    "roadmap",
    "handbook",
    "cheatsheet",
    "cheat-sheet",
    "interview",
    "study-notes",
    "lecture-notes",
    "course-notes",
    "reading-list",
    "paper-list",
    "papers-list",
    "awesome-list",
    "free-programming-books",
)
_NON_CODE_NAME_SUFFIXES = (
    "-resources",
    "-books",
    "-notes",
    "-papers",
    "-tutorial",
    "-tutorials",
    "-course",
    "-courses",
)
_NON_CODE_TOPICS = {
    "awesome",
    "awesome-list",
    "roadmap",
    "interview-preparation",
    "interview-questions",
    "cheatsheet",
    "reading-list",
    "curated-list",
}
_NON_CODE_DESC_PREFIXES = (
    "a curated list of",
    "curated list of",
    "collection of papers",
    "awesome list of",
)


class GitHubAPIError(RuntimeError):
    """Raised when the GitHub API request fails."""


class GitHubRateLimitError(GitHubAPIError):
    """Raised when GitHub API rate limits prevent completing the query."""


def is_hands_on_project(repo: Repository) -> bool:
    """Return True if a repository looks like a hands-on code project rather than a list/guide."""
    if not repo.language or repo.language.strip().lower() in _NON_CODE_LANGUAGES:
        return False

    short_name = repo.full_name.rsplit("/", 1)[-1].strip().lower()
    if (
        short_name == "awesome"
        or short_name.startswith("awesome-")
        or short_name.startswith("awesome_")
        or any(part in short_name for part in _NON_CODE_NAME_SUBSTRINGS)
        or any(short_name.endswith(suffix) for suffix in _NON_CODE_NAME_SUFFIXES)
    ):
        return False

    if any(tag.strip().lower() in _NON_CODE_TOPICS for tag in repo.topics):
        return False

    desc_lower = repo.description.strip().lower()
    if any(desc_lower.startswith(prefix) for prefix in _NON_CODE_DESC_PREFIXES):
        return False

    return True


def build_search_query(
    topic: str,
    *,
    since_date: date | None = None,
    created_since: date | None = None,
    min_stars: int = 10,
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


def sort_repositories(
    repos: Sequence[Repository],
    *,
    sort_by: str = "hype",
    now: datetime | None = None,
) -> list[Repository]:
    """Sort repositories by hype (stars/day velocity) or raw star count."""
    items = list(repos)
    if sort_by == "stars":
        items.sort(key=lambda r: (-r.stargazers_count, -r.forks_count, r.full_name.lower()))
        return items
    if sort_by == "hype":
        current = now or datetime.now(timezone.utc)
        items.sort(
            key=lambda r: (
                -round(r.stars_per_day(current), 6),
                -r.stargazers_count,
                -r.forks_count,
                r.full_name.lower(),
            )
        )
        return items
    raise ValueError(f"Unsupported sort_by {sort_by!r}; expected 'hype' or 'stars'.")


def _normalize_topic_specs(topics: Sequence[TopicSpec | str]) -> list[TopicSpec]:
    specs: list[TopicSpec] = []
    for item in topics:
        if isinstance(item, TopicSpec):
            specs.append(item)
        else:
            slug = str(item).strip()
            specs.append(TopicSpec(slug=slug, label=slug))
    return specs


class GitHubClient:
    """Client for querying top repositories from the GitHub Search API."""

    def __init__(
        self,
        *,
        token: str | None = None,
        timeout: float = 15.0,
        max_retries: int = 2,
        max_rate_limit_wait: float = 65.0,
        sleep_fn: Callable[[float], None] = time.sleep,
        urlopen_fn: Callable[..., Any] = urlopen,
    ) -> None:
        self.token = token
        self.timeout = timeout
        self.max_retries = max_retries
        self.max_rate_limit_wait = max_rate_limit_wait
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

    def _compute_rate_limit_wait(self, headers: Any) -> float:
        retry_after_raw = headers.get("Retry-After") if headers else None
        if retry_after_raw:
            try:
                return float(retry_after_raw)
            except ValueError:
                pass
        reset_raw = headers.get("X-RateLimit-Reset") if headers else None
        if reset_raw:
            try:
                reset_ts = float(reset_raw)
                return max(reset_ts - time.time() + 1.0, 1.0)
            except ValueError:
                pass
        return 0.0

    def search_topic(
        self,
        topic: str,
        *,
        since_date: date | None = None,
        created_since: date | None = None,
        min_stars: int = 10,
        per_page: int = 40,
        include_forks: bool = False,
        matched_topic: str | None = None,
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
        resolved_match = matched_topic or topic

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            request = Request(url, headers=self._headers(), method="GET")
            try:
                with self._urlopen(request, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                items = payload.get("items") or []
                return [
                    Repository.from_github_item(item, matched_topic=resolved_match)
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
                is_rate_limit = exc.code == 429 or (
                    exc.code == 403 and (remaining == "0" or "rate limit" in body.lower())
                )
                if is_rate_limit:
                    wait_seconds = self._compute_rate_limit_wait(headers)
                    if (
                        attempt < self.max_retries
                        and 0 < wait_seconds <= self.max_rate_limit_wait
                    ):
                        logger.info(
                            "GitHub rate limit hit on topic %r; waiting %.1fs before retry.",
                            topic,
                            wait_seconds,
                        )
                        self._sleep(wait_seconds)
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

    def _collect_for_spec(
        self,
        spec: TopicSpec,
        *,
        since_date: date | None,
        created_since: date | None,
        min_stars: int,
        per_topic_limit: int,
        include_forks: bool,
        hands_on_only: bool,
        first_request_done: bool,
    ) -> tuple[dict[int, Repository], bool]:
        by_id: dict[int, Repository] = {}
        made_request = first_request_done
        for query_tag in spec.effective_query_topics:
            if made_request and not self.token:
                self._sleep(0.4)
            repos = self.search_topic(
                query_tag,
                since_date=since_date,
                created_since=created_since,
                min_stars=min_stars,
                per_page=per_topic_limit,
                include_forks=include_forks,
                matched_topic=spec.slug,
            )
            made_request = True
            for repo in repos:
                if repo.archived or (repo.is_fork and not include_forks):
                    continue
                if hands_on_only and not is_hands_on_project(repo):
                    continue
                by_id.setdefault(repo.repo_id, repo)
        return by_id, made_request

    def fetch_repositories_by_topic(
        self,
        topics: Sequence[TopicSpec | str],
        *,
        since_date: date | None = None,
        created_since: date | None = None,
        fallback_created_since: date | None = None,
        min_results_per_topic: int = 0,
        min_stars: int = 10,
        per_topic_limit: int = 40,
        include_forks: bool = False,
        hands_on_only: bool = True,
        sort_by: str = "hype",
        now: datetime | None = None,
    ) -> dict[str, list[Repository]]:
        """Fetch, filter, widen if needed, and rank repositories separately for each topic."""
        specs = _normalize_topic_specs(topics)
        results: dict[str, list[Repository]] = {}
        succeeded_topics = 0
        made_request = False

        for spec in specs:
            try:
                by_id, made_request = self._collect_for_spec(
                    spec,
                    since_date=since_date,
                    created_since=created_since,
                    min_stars=min_stars,
                    per_topic_limit=per_topic_limit,
                    include_forks=include_forks,
                    hands_on_only=hands_on_only,
                    first_request_done=made_request,
                )
                succeeded_topics += 1
            except GitHubRateLimitError as exc:
                if succeeded_topics > 0:
                    logger.warning("%s Continuing with partial results.", exc)
                    break
                raise

            if (
                fallback_created_since is not None
                and (created_since is None or fallback_created_since < created_since)
                and len(by_id) < min_results_per_topic
            ):
                logger.info(
                    "Topic %r returned %d repo(s); widening creation window to %s.",
                    spec.slug,
                    len(by_id),
                    fallback_created_since.isoformat(),
                )
                try:
                    wider_by_id, made_request = self._collect_for_spec(
                        spec,
                        since_date=since_date,
                        created_since=fallback_created_since,
                        min_stars=min_stars,
                        per_topic_limit=per_topic_limit,
                        include_forks=include_forks,
                        hands_on_only=hands_on_only,
                        first_request_done=made_request,
                    )
                    for repo_id, repo in wider_by_id.items():
                        by_id.setdefault(repo_id, repo)
                except GitHubRateLimitError as exc:
                    logger.warning("%s Keeping primary results for topic %r.", exc, spec.slug)

            results[spec.slug] = sort_repositories(
                list(by_id.values()),
                sort_by=sort_by,
                now=now,
            )

        return results

    def fetch_top_repositories(
        self,
        topics: Sequence[TopicSpec | str],
        *,
        since_date: date | None = None,
        created_since: date | None = None,
        fallback_created_since: date | None = None,
        min_results_per_topic: int = 0,
        min_stars: int = 10,
        per_topic_limit: int = 40,
        include_forks: bool = False,
        hands_on_only: bool = True,
        sort_by: str = "hype",
        now: datetime | None = None,
    ) -> list[Repository]:
        """Fetch, deduplicate, and rank repositories combined across multiple CS topics."""
        by_topic = self.fetch_repositories_by_topic(
            topics,
            since_date=since_date,
            created_since=created_since,
            fallback_created_since=fallback_created_since,
            min_results_per_topic=min_results_per_topic,
            min_stars=min_stars,
            per_topic_limit=per_topic_limit,
            include_forks=include_forks,
            hands_on_only=hands_on_only,
            sort_by=sort_by,
            now=now,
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
        return sort_repositories(merged, sort_by=sort_by, now=now)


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

"""Tests for the GitHub Search API client."""

from __future__ import annotations

from datetime import date
import io
import json
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

from cs_project_radar.github_client import (
    GitHubClient,
    GitHubRateLimitError,
    build_search_query,
    load_repositories_from_file,
)


class _FakeHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self._data = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


def _make_item(
    repo_id: int,
    full_name: str,
    stars: int,
    *,
    forks: int = 10,
    is_fork: bool = False,
    archived: bool = False,
) -> dict:
    return {
        "id": repo_id,
        "full_name": full_name,
        "html_url": f"https://github.com/{full_name}",
        "description": f"Description for {full_name}",
        "stargazers_count": stars,
        "forks_count": forks,
        "language": "Python",
        "topics": ["llm"],
        "pushed_at": "2026-11-20T00:00:00Z",
        "created_at": "2026-01-01T00:00:00Z",
        "fork": is_fork,
        "archived": archived,
    }


class TestGitHubClient(unittest.TestCase):
    def test_build_search_query(self) -> None:
        query = build_search_query(
            "llm",
            since_date=date(2026, 11, 12),
            created_since=date(2026, 10, 27),
            min_stars=150,
            include_forks=False,
        )
        self.assertEqual(
            query,
            "topic:llm pushed:>=2026-11-12 created:>=2026-10-27 stars:>=150 archived:false is:public fork:false",
        )

    def test_fetch_top_repositories_deduplicates_merges_and_sorts(self) -> None:
        seen_headers: list[dict[str, str]] = []

        def fake_urlopen(request, timeout=15.0):
            seen_headers.append(dict(request.header_items()))
            qs = parse_qs(urlparse(request.full_url).query)
            q = qs["q"][0]
            if "topic:llm" in q:
                return _FakeHTTPResponse(
                    {
                        "items": [
                            _make_item(1, "org/shared-repo", 5000, forks=200),
                            _make_item(2, "org/forked-repo", 9000, is_fork=True),
                            _make_item(3, "org/archived-repo", 8000, archived=True),
                        ]
                    }
                )
            return _FakeHTTPResponse(
                {
                    "items": [
                        _make_item(1, "org/shared-repo", 5000, forks=200),
                        _make_item(4, "org/db-engine", 5000, forks=350),
                    ]
                }
            )

        client = GitHubClient(token="ghp_test", urlopen_fn=fake_urlopen, sleep_fn=lambda _: None)
        repos = client.fetch_top_repositories(["llm", "database"], since_date=date(2026, 11, 12))

        self.assertEqual([r.full_name for r in repos], ["org/db-engine", "org/shared-repo"])
        shared = repos[1]
        self.assertEqual(shared.matched_topics, ("database", "llm"))
        self.assertEqual(seen_headers[0].get("Authorization"), "Bearer ghp_test")

    def test_fetch_repositories_by_topic_ranks_separately(self) -> None:
        def fake_urlopen(request, timeout=15.0):
            q = parse_qs(urlparse(request.full_url).query)["q"][0]
            if "topic:llm" in q:
                return _FakeHTTPResponse(
                    {"items": [_make_item(1, "org/llm-low", 200), _make_item(2, "org/llm-high", 900)]}
                )
            return _FakeHTTPResponse(
                {"items": [_make_item(3, "org/db-top", 3000), _make_item(4, "org/db-fork", 9999, is_fork=True)]}
            )

        client = GitHubClient(urlopen_fn=fake_urlopen, sleep_fn=lambda _: None)
        by_topic = client.fetch_repositories_by_topic(["llm", "database"])
        self.assertEqual([r.full_name for r in by_topic["llm"]], ["org/llm-high", "org/llm-low"])
        self.assertEqual([r.full_name for r in by_topic["database"]], ["org/db-top"])

    def test_rate_limit_partial_vs_total_failure(self) -> None:
        def rate_limit_error(url: str) -> HTTPError:
            return HTTPError(
                url=url,
                code=403,
                msg="rate limit exceeded",
                hdrs={"X-RateLimit-Remaining": "0"},
                fp=io.BytesIO(b'{"message": "API rate limit exceeded"}'),
            )

        def partial_urlopen(request, timeout=15.0):
            q = parse_qs(urlparse(request.full_url).query)["q"][0]
            if "topic:llm" in q:
                return _FakeHTTPResponse({"items": [_make_item(10, "org/ok-repo", 1200)]})
            raise rate_limit_error(request.full_url)

        partial_client = GitHubClient(urlopen_fn=partial_urlopen, sleep_fn=lambda _: None)
        repos = partial_client.fetch_top_repositories(["llm", "compilers"])
        self.assertEqual(len(repos), 1)
        self.assertEqual(repos[0].full_name, "org/ok-repo")

        by_topic = partial_client.fetch_repositories_by_topic(["llm", "compilers"])
        self.assertEqual(list(by_topic.keys()), ["llm"])

        def total_fail_urlopen(request, timeout=15.0):
            raise rate_limit_error(request.full_url)

        fail_client = GitHubClient(urlopen_fn=total_fail_urlopen, sleep_fn=lambda _: None)
        with self.assertRaises(GitHubRateLimitError):
            fail_client.fetch_top_repositories(["llm"])

    def test_load_repositories_from_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_path = Path(tmpdir) / "mock.json"
            mock_path.write_text(
                json.dumps(
                    {
                        "items": [
                            _make_item(1, "org/low", 200),
                            _make_item(2, "org/high", 2500),
                            _make_item(3, "org/archived", 9999, archived=True),
                        ]
                    }
                ),
                encoding="utf-8",
            )
            repos = load_repositories_from_file(mock_path)
            self.assertEqual([r.full_name for r in repos], ["org/high", "org/low"])

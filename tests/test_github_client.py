"""Tests for the GitHub Search API client."""

from __future__ import annotations

from datetime import date, datetime, timezone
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
    is_hands_on_project,
    load_repositories_from_file,
    sort_repositories,
)
from cs_project_radar.models import Repository, TopicSpec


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
    created_at: str = "2026-11-20T00:00:00Z",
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
        "pushed_at": "2026-11-25T00:00:00Z",
        "created_at": created_at,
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

    def test_sort_repositories_hype_vs_stars(self) -> None:
        now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        fresh_viral = Repository.from_github_item(
            _make_item(1, "org/fresh-viral", 800, created_at="2026-11-25T12:00:00Z")
        )
        older_larger = Repository.from_github_item(
            _make_item(2, "org/older-larger", 1200, created_at="2026-11-01T12:00:00Z")
        )
        by_hype = sort_repositories([older_larger, fresh_viral], sort_by="hype", now=now)
        self.assertEqual([r.full_name for r in by_hype], ["org/fresh-viral", "org/older-larger"])

        by_stars = sort_repositories([older_larger, fresh_viral], sort_by="stars", now=now)
        self.assertEqual([r.full_name for r in by_stars], ["org/older-larger", "org/fresh-viral"])

    def test_fetch_top_repositories_deduplicates_merges_and_sorts(self) -> None:
        seen_headers: list[dict[str, str]] = []
        now = datetime(2026, 11, 26, 0, 0, tzinfo=timezone.utc)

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
        repos = client.fetch_top_repositories(
            ["llm", "database"],
            created_since=date(2026, 10, 27),
            sort_by="hype",
            now=now,
        )

        self.assertEqual([r.full_name for r in repos], ["org/db-engine", "org/shared-repo"])
        shared = repos[1]
        self.assertEqual(shared.matched_topics, ("database", "llm"))
        self.assertEqual(seen_headers[0].get("Authorization"), "Bearer ghp_test")

    def test_fetch_repositories_by_topic_widens_with_fallback_created_since(self) -> None:
        queries: list[str] = []
        now = datetime(2026, 11, 26, 0, 0, tzinfo=timezone.utc)

        def fake_urlopen(request, timeout=15.0):
            q = parse_qs(urlparse(request.full_url).query)["q"][0]
            queries.append(q)
            if "created:>=2026-10-27" in q:
                return _FakeHTTPResponse(
                    {"items": [_make_item(1, "org/new-compiler", 200, created_at="2026-11-24T00:00:00Z")]}
                )
            return _FakeHTTPResponse(
                {
                    "items": [
                        _make_item(1, "org/new-compiler", 200, created_at="2026-11-24T00:00:00Z"),
                        _make_item(2, "org/older-compiler", 500, created_at="2026-09-10T00:00:00Z"),
                    ]
                }
            )

        client = GitHubClient(urlopen_fn=fake_urlopen, sleep_fn=lambda _: None)
        by_topic = client.fetch_repositories_by_topic(
            ["compilers"],
            created_since=date(2026, 10, 27),
            fallback_created_since=date(2026, 8, 28),
            min_results_per_topic=5,
            sort_by="hype",
            now=now,
        )
        self.assertEqual(len(queries), 2)
        self.assertEqual(
            [r.full_name for r in by_topic["compilers"]],
            ["org/new-compiler", "org/older-compiler"],
        )

    def test_is_hands_on_project_and_multi_query_topics(self) -> None:
        code_repo = Repository.from_github_item(
            _make_item(1, "org/agent-runner", 500)
        )
        self.assertTrue(is_hands_on_project(code_repo))

        no_lang = Repository.from_github_item(
            {**_make_item(2, "org/tools", 500), "language": None}
        )
        md_repo = Repository.from_github_item(
            {**_make_item(3, "org/notes", 500), "language": "Markdown"}
        )
        awesome_repo = Repository.from_github_item(
            _make_item(4, "org/awesome-ai-tools", 500)
        )
        roadmap_repo = Repository.from_github_item(
            _make_item(5, "org/ml-roadmap-2027", 500)
        )
        handbook_repo = Repository.from_github_item(
            _make_item(6, "org/data-handbook", 500)
        )
        curated_desc = Repository.from_github_item(
            {**_make_item(7, "org/ai-hub", 500), "description": "A curated list of ML papers"}
        )
        awesome_tag = Repository.from_github_item(
            {**_make_item(8, "org/ml-index", 500), "topics": ["awesome-list"]}
        )

        for non_code in (no_lang, md_repo, awesome_repo, roadmap_repo, handbook_repo, curated_desc, awesome_tag):
            self.assertFalse(is_hands_on_project(non_code), msg=non_code.full_name)

        def fake_urlopen(request, timeout=15.0):
            q = parse_qs(urlparse(request.full_url).query)["q"][0]
            if "topic:mlops" in q:
                return _FakeHTTPResponse(
                    {
                        "items": [
                            _make_item(10, "org/awesome-mlops", 900),
                            _make_item(11, "org/mlops-runner", 400),
                        ]
                    }
                )
            return _FakeHTTPResponse({"items": [_make_item(12, "org/dl-trainer", 700)]})

        spec = TopicSpec(slug="mlops", label="MLOps & Deep Learning", query_topics=("mlops", "deep-learning"))
        client = GitHubClient(urlopen_fn=fake_urlopen, sleep_fn=lambda _: None)
        filtered = client.fetch_repositories_by_topic([spec], hands_on_only=True)
        self.assertEqual(
            [r.full_name for r in filtered["mlops"]],
            ["org/dl-trainer", "org/mlops-runner"],
        )
        self.assertEqual(filtered["mlops"][0].matched_topics, ("mlops",))

        unfiltered = client.fetch_repositories_by_topic([spec], hands_on_only=False)
        self.assertEqual(len(unfiltered["mlops"]), 3)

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

        partial_client = GitHubClient(
            urlopen_fn=partial_urlopen,
            sleep_fn=lambda _: None,
            max_rate_limit_wait=0.0,
        )
        repos = partial_client.fetch_top_repositories(["llm", "compilers"])
        self.assertEqual(len(repos), 1)
        self.assertEqual(repos[0].full_name, "org/ok-repo")

        by_topic = partial_client.fetch_repositories_by_topic(["llm", "compilers"])
        self.assertEqual(list(by_topic.keys()), ["llm"])

        def total_fail_urlopen(request, timeout=15.0):
            raise rate_limit_error(request.full_url)

        fail_client = GitHubClient(
            urlopen_fn=total_fail_urlopen,
            sleep_fn=lambda _: None,
            max_rate_limit_wait=0.0,
        )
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

"""Command-line interface and orchestration for CS Project Radar."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
import sys
import time
from typing import Callable, Sequence

from .config import build_config
from .formatter import format_digest, format_topic_digest
from .forum_topics import ForumTopicStore
from .github_client import (
    GitHubAPIError,
    GitHubClient,
    is_hands_on_project,
    load_repositories_from_file,
    sort_repositories,
)
from .history import HistoryStore
from .models import RadarConfig, Repository, TopicSpec
from .telegram_client import TelegramAPIError, TelegramClient

logger = logging.getLogger(__name__)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        prog="cs-project-radar",
        description="Extract newly created & hyped CS GitHub repositories and push General Top 20 + per-topic Top 10 digests to Telegram.",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=None,
        help="Number of repos to post per topic digest (default: 10).",
    )
    parser.add_argument(
        "--general-top",
        type=int,
        default=None,
        help="Number of top overall CS repos to post in the General topic (default: 20, 0 disables).",
    )
    parser.add_argument(
        "--no-general",
        action="store_true",
        help="Disable posting the overall Top N digest to the General topic.",
    )
    parser.add_argument(
        "--general-only",
        action="store_true",
        help="Only post the overall Top N digest to the General topic and skip per-topic threads.",
    )
    parser.add_argument(
        "--topics",
        type=str,
        default=None,
        help="Comma-separated GitHub topics (overrides config/topics.json).",
    )
    parser.add_argument(
        "--topic-filter",
        type=str,
        default=None,
        help="Comma-separated subset of topic slugs from config/topics.json to run.",
    )
    parser.add_argument(
        "--topics-file",
        type=Path,
        default=None,
        help="Path to JSON file containing {'topics': [...]}.",
    )
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=None,
        help="Optional filter: require repositories pushed within the last N days (default: 0, disabled).",
    )
    parser.add_argument(
        "--created-within-days",
        type=int,
        default=None,
        help="Primary window: require repositories created within the last N days (default: 30, 0 disables).",
    )
    parser.add_argument(
        "--fallback-created-days",
        type=int,
        default=None,
        help="Wider creation window (days) used automatically if a niche topic has fewer than --top repos (default: 90, 0 disables).",
    )
    parser.add_argument(
        "--min-stars",
        type=int,
        default=None,
        help="Minimum star count filter (default: 10).",
    )
    parser.add_argument(
        "--sort",
        choices=("hype", "stars"),
        default=None,
        help="Ranking mode: 'hype' (stars/day velocity, default) or 'stars' (total stars).",
    )
    parser.add_argument(
        "--per-topic-limit",
        type=int,
        default=None,
        help="Number of results fetched per topic (default: 30).",
    )
    parser.add_argument(
        "--cooldown-days",
        type=int,
        default=None,
        help="Days before a posted repo may appear again; 0 means never repost (default: 30).",
    )
    parser.add_argument(
        "--history-file",
        type=Path,
        default=None,
        help="Path to posted history JSON (default: data/posted_history.json).",
    )
    parser.add_argument(
        "--no-history",
        action="store_true",
        help="Disable history filtering and do not write posted history.",
    )
    parser.add_argument(
        "--combined",
        action="store_true",
        help="Send a single combined Top N digest instead of General + per-topic forum threads.",
    )
    parser.add_argument(
        "--forum-topics-file",
        type=Path,
        default=None,
        help="Path to Telegram forum topic thread mapping JSON (default: data/forum_topics.json).",
    )
    parser.add_argument(
        "--no-auto-create-topics",
        action="store_true",
        help="Do not automatically create missing Telegram forum topics.",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=Path(".env"),
        help="Path to .env file (default: .env).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print formatted digest(s) to stdout without calling Telegram or updating state files.",
    )
    parser.add_argument(
        "--mock-input",
        type=Path,
        default=None,
        help="Load candidate repositories from a local JSON file instead of querying GitHub.",
    )
    parser.add_argument(
        "--include-forks",
        action="store_true",
        help="Include forked repositories in search results.",
    )
    parser.add_argument(
        "--include-non-code",
        action="store_true",
        help="Include awesome-lists, roadmaps, handbooks, and markdown-only repositories.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    return parser.parse_args(argv)


def _group_mock_repositories(
    repos: Sequence[Repository],
    topics: Sequence[TopicSpec],
    *,
    sort_by: str,
    now: datetime,
) -> dict[str, list[Repository]]:
    grouped: dict[str, list[Repository]] = {t.slug: [] for t in topics}
    for repo in repos:
        tags = set(repo.matched_topics) | set(repo.topics)
        matched_any = False
        for t in topics:
            if t.slug in tags:
                grouped[t.slug].append(repo.with_matched_topics((t.slug,)))
                matched_any = True
        if not matched_any and topics:
            first_slug = topics[0].slug
            grouped[first_slug].append(repo.with_matched_topics((first_slug,)))
    for slug in grouped:
        grouped[slug] = sort_repositories(grouped[slug], sort_by=sort_by, now=now)
    return grouped


def _merge_candidates_across_topics(
    candidates_by_topic: dict[str, list[Repository]],
    *,
    sort_by: str = "hype",
    now: datetime | None = None,
) -> list[Repository]:
    by_id: dict[int, Repository] = {}
    matched_map: dict[int, list[str]] = {}
    for topic_slug, repos in candidates_by_topic.items():
        for repo in repos:
            bucket = matched_map.setdefault(repo.repo_id, [])
            for mt in repo.matched_topics or (topic_slug,):
                if mt not in bucket:
                    bucket.append(mt)
            by_id[repo.repo_id] = repo

    merged = [
        repo.with_matched_topics(tuple(sorted(matched_map[repo.repo_id])))
        for repo in by_id.values()
    ]
    return sort_repositories(merged, sort_by=sort_by, now=now)


def _resolve_telegram_client(
    config: RadarConfig,
    telegram_client: TelegramClient | None,
) -> TelegramClient | None:
    if telegram_client is not None:
        return telegram_client
    if not config.telegram_bot_token or not config.telegram_chat_id:
        print(
            "Error: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set unless --dry-run is used.",
            file=sys.stderr,
        )
        return None
    return TelegramClient(
        bot_token=config.telegram_bot_token,
        chat_id=config.telegram_chat_id,
    )


def _send_to_forum_topic(
    *,
    topic: TopicSpec,
    messages: Sequence[str],
    telegram_client: TelegramClient,
    forum_store: ForumTopicStore,
    chat_id: str,
    auto_create_topics: bool,
) -> int | None:
    thread_id = forum_store.get_thread_id(topic, chat_id)
    if thread_id is None and auto_create_topics:
        thread_id = telegram_client.create_forum_topic(topic.label)
        forum_store.set_thread_id(topic.slug, thread_id, chat_id)
        forum_store.save()
        logger.info("Created Telegram forum topic %r (thread_id=%d).", topic.label, thread_id)

    try:
        telegram_client.send_digest(messages, message_thread_id=thread_id)
        return thread_id
    except TelegramAPIError as exc:
        if (
            thread_id is not None
            and auto_create_topics
            and "message thread not found" in str(exc).lower()
        ):
            logger.warning(
                "Stale thread_id=%d for topic %r; recreating forum topic.",
                thread_id,
                topic.label,
            )
            forum_store.clear_thread_id(topic.slug)
            new_thread_id = telegram_client.create_forum_topic(topic.label)
            forum_store.set_thread_id(topic.slug, new_thread_id, chat_id)
            forum_store.save()
            telegram_client.send_digest(messages, message_thread_id=new_thread_id)
            return new_thread_id
        raise


def _run_combined(
    config: RadarConfig,
    *,
    github_client: GitHubClient | None,
    telegram_client: TelegramClient | None,
    mock_input: Path | None,
    current_time: datetime,
    since_date,
    created_since,
    fallback_created_since,
) -> int:
    topic_slugs = [t.slug for t in config.topics]
    if mock_input is not None:
        candidates = load_repositories_from_file(mock_input)
        if not config.include_forks:
            candidates = [r for r in candidates if not r.is_fork]
        if config.hands_on_only:
            candidates = [r for r in candidates if is_hands_on_project(r)]
        candidates = sort_repositories(candidates, sort_by=config.sort_by, now=current_time)
    else:
        gh = github_client or GitHubClient(token=config.github_token)
        candidates = gh.fetch_top_repositories(
            config.topics,
            since_date=since_date,
            created_since=created_since,
            fallback_created_since=fallback_created_since,
            min_results_per_topic=config.top_n,
            min_stars=config.min_stars,
            per_topic_limit=config.per_topic_limit,
            include_forks=config.include_forks,
            hands_on_only=config.hands_on_only,
            sort_by=config.sort_by,
            now=current_time,
        )

    history = HistoryStore.load(config.history_path) if config.use_history else None
    eligible = (
        history.filter_unposted(candidates, now=current_time, cooldown_days=config.cooldown_days)
        if history is not None
        else candidates
    )

    selected = eligible[: config.top_n]
    if not selected:
        logger.info("No eligible repositories found to post.")
        return 0

    messages = format_digest(
        selected,
        title=config.title,
        topics=topic_slugs,
        generated_at=current_time,
        max_message_length=config.max_message_length,
        description_max_chars=config.description_max_chars,
    )

    if config.dry_run:
        separator = "\n\n" + ("-" * 40) + "\n\n"
        print(separator.join(messages))
        return 0

    client = _resolve_telegram_client(config, telegram_client)
    if client is None:
        return 2

    client.send_digest(messages)
    if history is not None:
        history.record_posted(selected, now=current_time)
        history.save()

    logger.info("Posted %d repositories across %d Telegram message(s).", len(selected), len(messages))
    return 0


def _run_per_topic(
    config: RadarConfig,
    *,
    github_client: GitHubClient | None,
    telegram_client: TelegramClient | None,
    mock_input: Path | None,
    current_time: datetime,
    since_date,
    created_since,
    fallback_created_since,
    sleep_fn: Callable[[float], None],
) -> int:
    topic_slugs = [t.slug for t in config.topics]
    if mock_input is not None:
        mock_repos = load_repositories_from_file(mock_input)
        if not config.include_forks:
            mock_repos = [r for r in mock_repos if not r.is_fork]
        if config.hands_on_only:
            mock_repos = [r for r in mock_repos if is_hands_on_project(r)]
        candidates_by_topic = _group_mock_repositories(
            mock_repos,
            config.topics,
            sort_by=config.sort_by,
            now=current_time,
        )
    else:
        gh = github_client or GitHubClient(token=config.github_token)
        candidates_by_topic = gh.fetch_repositories_by_topic(
            config.topics,
            since_date=since_date,
            created_since=created_since,
            fallback_created_since=fallback_created_since,
            min_results_per_topic=config.top_n,
            min_stars=config.min_stars,
            per_topic_limit=config.per_topic_limit,
            include_forks=config.include_forks,
            hands_on_only=config.hands_on_only,
            sort_by=config.sort_by,
            now=current_time,
        )

    history = HistoryStore.load(config.history_path) if config.use_history else None
    seen_repo_ids: set[int] = set()

    client: TelegramClient | None = None
    forum_store: ForumTopicStore | None = None
    chat_id = config.telegram_chat_id or ""
    if not config.dry_run:
        client = _resolve_telegram_client(config, telegram_client)
        if client is None:
            return 2
        chat_id = client.chat_id
        if not config.general_only:
            forum_store = ForumTopicStore.load(config.forum_topics_path)

    total_posted = 0
    dry_run_sections: list[str] = []

    if config.general_top_n > 0:
        merged_candidates = _merge_candidates_across_topics(
            candidates_by_topic,
            sort_by=config.sort_by,
            now=current_time,
        )
        general_eligible = (
            history.filter_unposted(
                merged_candidates,
                now=current_time,
                cooldown_days=config.cooldown_days,
                scope="general",
            )
            if history is not None
            else merged_candidates
        )
        general_selected = general_eligible[: config.general_top_n]
        if general_selected:
            general_messages = format_digest(
                general_selected,
                title=f"{config.title} — General",
                topics=topic_slugs,
                generated_at=current_time,
                max_message_length=config.max_message_length,
                description_max_chars=config.description_max_chars,
            )
            if config.dry_run:
                section = (
                    f"=== General Topic (Top {len(general_selected)}) ===\n"
                    + "\n\n".join(general_messages)
                )
                dry_run_sections.append(section)
            else:
                assert client is not None
                client.send_digest(general_messages, message_thread_id=None)
                if history is not None:
                    history.record_posted(general_selected, now=current_time, scope="general")
                    history.save()
                total_posted += len(general_selected)
                logger.info(
                    "Posted %d repositories to General topic across %d message(s).",
                    len(general_selected),
                    len(general_messages),
                )
                if not config.general_only and config.topics and config.inter_topic_delay > 0:
                    sleep_fn(config.inter_topic_delay)
        else:
            logger.info("No eligible repositories found for General topic; skipping.")

    if config.general_only:
        if config.dry_run:
            if dry_run_sections:
                print(("\n\n" + ("=" * 48) + "\n\n").join(dry_run_sections))
            else:
                logger.info("No eligible repositories found to post.")
        return 0

    for idx, topic in enumerate(config.topics):
        topic_candidates = candidates_by_topic.get(topic.slug, [])
        if history is not None:
            topic_candidates = history.filter_unposted(
                topic_candidates,
                now=current_time,
                cooldown_days=config.cooldown_days,
                scope="topics",
            )
        eligible = [r for r in topic_candidates if r.repo_id not in seen_repo_ids]
        selected = eligible[: config.top_n]
        if not selected:
            logger.info("No eligible repositories found for topic %r; skipping.", topic.slug)
            continue

        messages = format_topic_digest(
            selected,
            topic=topic,
            title=config.title,
            generated_at=current_time,
            max_message_length=config.max_message_length,
            description_max_chars=config.description_max_chars,
        )

        if config.dry_run:
            section = f"=== Topic: {topic.label} (#{topic.slug}) ===\n" + "\n\n".join(messages)
            dry_run_sections.append(section)
            seen_repo_ids.update(r.repo_id for r in selected)
            continue

        assert client is not None and forum_store is not None
        thread_id = _send_to_forum_topic(
            topic=topic,
            messages=messages,
            telegram_client=client,
            forum_store=forum_store,
            chat_id=chat_id,
            auto_create_topics=config.auto_create_topics,
        )

        seen_repo_ids.update(r.repo_id for r in selected)
        if history is not None:
            history.record_posted(selected, now=current_time, scope="topics")
            history.save()

        total_posted += len(selected)
        logger.info(
            "Posted %d repositories for topic %r (thread_id=%s).",
            len(selected),
            topic.label,
            thread_id,
        )

        if idx < len(config.topics) - 1 and config.inter_topic_delay > 0:
            sleep_fn(config.inter_topic_delay)

    if config.dry_run:
        if dry_run_sections:
            print(("\n\n" + ("=" * 48) + "\n\n").join(dry_run_sections))
        else:
            logger.info("No eligible repositories found to post.")
        return 0

    logger.info("Finished posting %d repositories across CS topics.", total_posted)
    return 0


def run_radar(
    config: RadarConfig,
    *,
    github_client: GitHubClient | None = None,
    telegram_client: TelegramClient | None = None,
    mock_input: Path | None = None,
    now: datetime | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> int:
    """Execute the extract -> filter -> format -> publish -> record pipeline."""
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)

    since_date = (
        (current_time - timedelta(days=config.lookback_days)).date()
        if config.lookback_days > 0
        else None
    )
    created_since = (
        (current_time - timedelta(days=config.created_within_days)).date()
        if config.created_within_days is not None and config.created_within_days > 0
        else None
    )
    fallback_created_since = (
        (current_time - timedelta(days=config.fallback_created_days)).date()
        if config.fallback_created_days is not None and config.fallback_created_days > 0
        else None
    )

    if config.per_topic_mode:
        return _run_per_topic(
            config,
            github_client=github_client,
            telegram_client=telegram_client,
            mock_input=mock_input,
            current_time=current_time,
            since_date=since_date,
            created_since=created_since,
            fallback_created_since=fallback_created_since,
            sleep_fn=sleep_fn,
        )
    return _run_combined(
        config,
        github_client=github_client,
        telegram_client=telegram_client,
        mock_input=mock_input,
        current_time=current_time,
        since_date=since_date,
        created_since=created_since,
        fallback_created_since=fallback_created_since,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s: %(message)s",
    )

    cli_topics = (
        [t.strip() for t in args.topics.split(",") if t.strip()]
        if args.topics is not None
        else None
    )
    topic_filter = (
        [t.strip() for t in args.topic_filter.split(",") if t.strip()]
        if args.topic_filter is not None
        else None
    )
    general_top_n = 0 if args.no_general else args.general_top

    try:
        config = build_config(
            env_file=args.env_file,
            topics_file=args.topics_file,
            cli_topics=cli_topics,
            topic_filter=topic_filter,
            top_n=args.top,
            lookback_days=args.lookback_days,
            created_within_days=args.created_within_days,
            fallback_created_days=args.fallback_created_days,
            min_stars=args.min_stars,
            sort_by=args.sort,
            per_topic_limit=args.per_topic_limit,
            cooldown_days=args.cooldown_days,
            include_forks=args.include_forks,
            hands_on_only=False if args.include_non_code else None,
            history_path=args.history_file,
            use_history=not args.no_history,
            per_topic_mode=not args.combined,
            general_top_n=general_top_n,
            general_only=args.general_only,
            forum_topics_path=args.forum_topics_file,
            auto_create_topics=not args.no_auto_create_topics,
            dry_run=args.dry_run,
        )
        return run_radar(config, mock_input=args.mock_input)
    except (ValueError, GitHubAPIError, TelegramAPIError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

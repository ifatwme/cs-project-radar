"""Telegram HTML digest formatter for CS Project Radar."""

from __future__ import annotations

from datetime import datetime, timezone
import html
from typing import Callable, Sequence

from .models import Repository, TopicSpec


def format_stars(count: int) -> str:
    """Format a star count compactly (e.g., 950 -> '950', 1234 -> '1.2k', 1200000 -> '1.2M')."""
    if count >= 1_000_000:
        value = f"{count / 1_000_000:.1f}"
        return f"{value.removesuffix('.0')}M"
    if count >= 1_000:
        value = f"{count / 1_000:.1f}"
        return f"{value.removesuffix('.0')}k"
    return str(count)


def format_velocity(stars_per_day: float) -> str:
    """Format star velocity compactly as stars per day (e.g., '895/d', '1.2k/d', '4.5/d')."""
    if stars_per_day >= 1_000:
        value = f"{stars_per_day / 1_000:.1f}"
        return f"{value.removesuffix('.0')}k/d"
    if stars_per_day >= 10:
        return f"{int(round(stars_per_day))}/d"
    return f"{stars_per_day:.1f}/d"


def truncate_description(text: str, max_chars: int = 140) -> str:
    """Normalize whitespace and truncate repository description cleanly."""
    normalized = " ".join(text.split())
    if not normalized:
        return "No description provided."
    if max_chars <= 0:
        return ""
    if len(normalized) <= max_chars:
        return normalized
    if max_chars <= 1:
        return "…"
    cutoff = max_chars - 1
    candidate = normalized[:cutoff].rstrip()
    if " " in candidate:
        word_boundary = candidate.rsplit(" ", 1)[0]
        if len(word_boundary) >= max_chars // 2:
            candidate = word_boundary
    return f"{candidate}…"


def _format_repo_item(
    repo: Repository,
    *,
    rank: int,
    generated_at: datetime,
    description_max_chars: int,
) -> str:
    url = html.escape(repo.html_url, quote=True)
    name = html.escape(repo.full_name, quote=True)
    stars = format_stars(repo.stargazers_count)
    language = html.escape(repo.language or "Unknown", quote=True)
    desc = html.escape(truncate_description(repo.description, description_max_chars), quote=True)
    created = repo.created_date()
    if created:
        velocity = format_velocity(repo.stars_per_day(generated_at))
        meta = f"⭐ {stars} (🔥 {velocity}) · 💻 {language} · 📅 {created}"
    else:
        tags = repo.matched_topics or repo.topics[:2]
        tags_text = html.escape(", ".join(f"#{t}" for t in tags[:3]) if tags else "#cs", quote=True)
        meta = f"⭐ {stars} · 💻 {language} · 🏷 {tags_text}"
    return (
        f"<b>{rank}. <a href=\"{url}\">{name}</a></b>\n"
        f"{meta}\n"
        f"{desc}"
    )


def _format_utc_date(generated_at: datetime) -> str:
    current = (
        generated_at.astimezone(timezone.utc)
        if generated_at.tzinfo
        else generated_at.replace(tzinfo=timezone.utc)
    )
    return current.strftime("%Y-%m-%d")


def _build_combined_header(
    *,
    title: str,
    repo_count: int,
    topics: Sequence[str],
    generated_at: datetime,
    part: tuple[int, int] | None = None,
) -> str:
    date_str = _format_utc_date(generated_at)
    escaped_title = html.escape(title, quote=True)
    part_suffix = f" (Part {part[0]}/{part[1]})" if part else ""
    topic_preview = ", ".join(topics[:5])
    if len(topics) > 5:
        topic_preview = f"{topic_preview}, +{len(topics) - 5} more"
    escaped_topics = html.escape(topic_preview, quote=True)
    return (
        f"<b>📡 {escaped_title} — Top {repo_count} GitHub Repos{part_suffix}</b>\n"
        f"<i>{date_str} · Newly created &amp; hyped · Topics: {escaped_topics}</i>"
    )


def _build_topic_header(
    *,
    topic: TopicSpec,
    title: str,
    repo_count: int,
    generated_at: datetime,
    part: tuple[int, int] | None = None,
) -> str:
    date_str = _format_utc_date(generated_at)
    escaped_label = html.escape(topic.label, quote=True)
    escaped_title = html.escape(title, quote=True)
    escaped_slug = html.escape(topic.slug, quote=True)
    part_suffix = f" (Part {part[0]}/{part[1]})" if part else ""
    return (
        f"<b>📡 {escaped_label} — Top {repo_count} GitHub Repos{part_suffix}</b>\n"
        f"<i>{date_str} · Newly created &amp; hyped · {escaped_title} · #{escaped_slug}</i>"
    )


def _assemble_chunks(
    items: Sequence[str],
    *,
    header_builder: Callable[[tuple[int, int] | None], str],
    max_message_length: int,
) -> list[str]:
    base_header = header_builder(None)
    single_message = f"{base_header}\n\n" + "\n\n".join(items)
    if len(single_message) <= max_message_length:
        return [single_message]

    part_header_reserve = header_builder((10, 10))
    groups: list[list[str]] = []
    current_group: list[str] = []
    current_len = len(part_header_reserve)

    for item in items:
        addition = 2 + len(item)
        if current_group and current_len + addition > max_message_length:
            groups.append(current_group)
            current_group = [item]
            current_len = len(part_header_reserve) + 2 + len(item)
        else:
            current_group.append(item)
            current_len += addition
    if current_group:
        groups.append(current_group)

    total_parts = len(groups)
    messages: list[str] = []
    for idx, group in enumerate(groups, start=1):
        header = header_builder((idx, total_parts))
        msg = f"{header}\n\n" + "\n\n".join(group)
        if len(msg) > max_message_length:
            msg = msg[:max_message_length]
        messages.append(msg)
    return messages


def _render_with_tightening(
    repos: Sequence[Repository],
    *,
    generated_at: datetime,
    header_builder: Callable[[tuple[int, int] | None], str],
    max_message_length: int,
    description_max_chars: int,
) -> list[str]:
    items = [
        _format_repo_item(
            repo,
            rank=idx,
            generated_at=generated_at,
            description_max_chars=description_max_chars,
        )
        for idx, repo in enumerate(repos, start=1)
    ]
    messages = _assemble_chunks(
        items,
        header_builder=header_builder,
        max_message_length=max_message_length,
    )
    if len(messages) == 1:
        return messages

    tighter_cap = min(description_max_chars, 80)
    if tighter_cap < description_max_chars:
        tighter_items = [
            _format_repo_item(
                repo,
                rank=idx,
                generated_at=generated_at,
                description_max_chars=tighter_cap,
            )
            for idx, repo in enumerate(repos, start=1)
        ]
        return _assemble_chunks(
            tighter_items,
            header_builder=header_builder,
            max_message_length=max_message_length,
        )

    return messages


def format_digest(
    repos: Sequence[Repository],
    *,
    title: str = "CS Project Radar",
    topics: Sequence[str] = (),
    generated_at: datetime | None = None,
    max_message_length: int = 4000,
    description_max_chars: int = 140,
) -> list[str]:
    """Format top repositories into one (or more if needed) combined Telegram HTML messages."""
    if not repos:
        return []

    timestamp = generated_at or datetime.now(timezone.utc)
    resolved_topics = tuple(topics) if topics else tuple(
        dict.fromkeys(t for r in repos for t in (r.matched_topics or r.topics[:1]))
    )
    return _render_with_tightening(
        repos,
        generated_at=timestamp,
        header_builder=lambda part: _build_combined_header(
            title=title,
            repo_count=len(repos),
            topics=resolved_topics,
            generated_at=timestamp,
            part=part,
        ),
        max_message_length=max_message_length,
        description_max_chars=description_max_chars,
    )


def format_topic_digest(
    repos: Sequence[Repository],
    *,
    topic: TopicSpec,
    title: str = "CS Project Radar",
    generated_at: datetime | None = None,
    max_message_length: int = 4000,
    description_max_chars: int = 140,
) -> list[str]:
    """Format top repositories for a single CS topic into Telegram HTML message(s)."""
    if not repos:
        return []

    timestamp = generated_at or datetime.now(timezone.utc)
    return _render_with_tightening(
        repos,
        generated_at=timestamp,
        header_builder=lambda part: _build_topic_header(
            topic=topic,
            title=title,
            repo_count=len(repos),
            generated_at=timestamp,
            part=part,
        ),
        max_message_length=max_message_length,
        description_max_chars=description_max_chars,
    )

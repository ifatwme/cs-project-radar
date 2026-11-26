"""Configuration loading for CS Project Radar."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Sequence

from .models import RadarConfig, TopicSpec


DEFAULT_TOPICS_FILE = Path("config/topics.json")
DEFAULT_HISTORY_FILE = Path("data/posted_history.json")
DEFAULT_FORUM_TOPICS_FILE = Path("data/forum_topics.json")
VALID_SORT_MODES = ("hype", "stars")
DEFAULT_TOPICS = (
    TopicSpec("machine-learning", "Machine Learning"),
    TopicSpec("llm", "LLM"),
    TopicSpec("ai-agents", "AI Agents"),
    TopicSpec("computer-vision", "Computer Vision"),
    TopicSpec("mlops", "MLOps & Deep Learning", query_topics=("mlops", "deep-learning")),
    TopicSpec("data-science", "Data Science", query_topics=("data-science", "data-analysis")),
    TopicSpec("data-engineering", "Data Engineering", query_topics=("data-engineering", "data-pipeline")),
    TopicSpec("software-engineering", "Software Engineering", query_topics=("software-engineering", "backend")),
    TopicSpec("developer-tools", "Developer Tools"),
    TopicSpec("devops", "DevOps & Cloud", query_topics=("devops", "kubernetes")),
    TopicSpec("distributed-systems", "Distributed Systems"),
    TopicSpec("database", "Databases"),
    TopicSpec("cybersecurity", "Cybersecurity"),
    TopicSpec("compilers", "Compilers"),
    TopicSpec("operating-system", "Operating Systems"),
    TopicSpec("algorithms", "Algorithms"),
    TopicSpec("robotics", "Robotics & Embodied AI"),
    TopicSpec("self-hosted", "Self-Hosted Apps"),
)

_ACRONYM_LABELS = {
    "llm": "LLM",
    "ai": "AI",
    "ml": "ML",
    "mlops": "MLOps",
    "devops": "DevOps",
    "nlp": "NLP",
    "os": "OS",
    "db": "DB",
    "gpu": "GPU",
    "api": "API",
}


def default_topic_label(slug: str) -> str:
    """Format a topic slug into a clean human-readable Telegram forum topic title."""
    words = [part for part in slug.strip().replace("_", "-").split("-") if part]
    if not words:
        return slug.strip()
    formatted = [_ACRONYM_LABELS.get(w.lower(), w.capitalize()) for w in words]
    return " ".join(formatted)


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


def load_dotenv(path: Path) -> dict[str, str]:
    """Load key=value pairs from a .env file without overwriting existing env vars."""
    if not path.exists():
        return {}

    parsed: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        cleaned = _strip_quotes(value.strip())
        parsed[key] = cleaned
        os.environ.setdefault(key, cleaned)
    return parsed


def _dedupe_strings(items: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return tuple(result)


def _dedupe_topic_specs(items: Sequence[TopicSpec]) -> list[TopicSpec]:
    seen: set[str] = set()
    result: list[TopicSpec] = []
    for item in items:
        slug = item.slug.strip()
        if slug and slug not in seen:
            seen.add(slug)
            label = item.label.strip() or default_topic_label(slug)
            query_topics = _dedupe_strings(item.query_topics)
            result.append(
                TopicSpec(
                    slug=slug,
                    label=label,
                    thread_id=item.thread_id,
                    query_topics=query_topics,
                )
            )
    return result


def load_topics_file(path: Path) -> list[TopicSpec]:
    """Load and validate topic specifications from a JSON file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("topics"), list):
        raise ValueError(f"Topics file {path} must contain a JSON object with a 'topics' list.")

    specs: list[TopicSpec] = []
    for entry in data["topics"]:
        if isinstance(entry, str):
            slug = entry.strip()
            if slug:
                specs.append(TopicSpec(slug=slug, label=default_topic_label(slug)))
        elif isinstance(entry, dict):
            slug = str(entry.get("slug") or "").strip()
            if not slug:
                continue
            label = str(entry.get("label") or "").strip() or default_topic_label(slug)
            raw_thread = entry.get("thread_id")
            thread_id = int(raw_thread) if raw_thread is not None else None
            raw_query_topics = entry.get("query_topics") or []
            if not isinstance(raw_query_topics, list):
                raise ValueError(
                    f"Topics file {path} 'query_topics' for {slug!r} must be a list of strings."
                )
            query_topics = _dedupe_strings([str(q) for q in raw_query_topics])
            specs.append(
                TopicSpec(
                    slug=slug,
                    label=label,
                    thread_id=thread_id,
                    query_topics=query_topics,
                )
            )
        else:
            raise ValueError(
                f"Topics file {path} entries must be strings or objects with 'slug', got {type(entry).__name__}."
            )

    topics = _dedupe_topic_specs(specs)
    if not topics:
        raise ValueError(f"Topics file {path} must contain at least one topic.")
    return topics


def _env_int(name: str) -> int | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer, got {raw!r}.") from exc


def _env_bool(name: str) -> bool | None:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return None
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"Environment variable {name} must be a boolean, got {raw!r}.")


def build_config(
    *,
    env_file: Path | None = Path(".env"),
    topics_file: Path | None = None,
    cli_topics: Sequence[str] | None = None,
    topic_filter: Sequence[str] | None = None,
    top_n: int | None = None,
    lookback_days: int | None = None,
    created_within_days: int | None = None,
    fallback_created_days: int | None = None,
    min_stars: int | None = None,
    sort_by: str | None = None,
    per_topic_limit: int | None = None,
    cooldown_days: int | None = None,
    include_forks: bool = False,
    hands_on_only: bool | None = None,
    history_path: Path | None = None,
    use_history: bool = True,
    per_topic_mode: bool = True,
    general_top_n: int | None = None,
    general_only: bool = False,
    forum_topics_path: Path | None = None,
    auto_create_topics: bool = True,
    inter_topic_delay: float = 1.5,
    dry_run: bool = False,
) -> RadarConfig:
    """Build a validated RadarConfig from defaults, topics file, env, and CLI flags."""
    if env_file is not None:
        load_dotenv(env_file)

    resolved_topics: list[TopicSpec]
    if cli_topics:
        resolved_topics = _dedupe_topic_specs(
            [TopicSpec(slug=t.strip(), label=default_topic_label(t)) for t in cli_topics if t.strip()]
        )
    elif os.environ.get("RADAR_TOPICS", "").strip():
        resolved_topics = _dedupe_topic_specs(
            [
                TopicSpec(slug=t.strip(), label=default_topic_label(t))
                for t in os.environ["RADAR_TOPICS"].split(",")
                if t.strip()
            ]
        )
    elif topics_file is not None:
        resolved_topics = load_topics_file(topics_file)
    elif DEFAULT_TOPICS_FILE.exists():
        resolved_topics = load_topics_file(DEFAULT_TOPICS_FILE)
    else:
        resolved_topics = list(DEFAULT_TOPICS)

    if topic_filter:
        wanted = _dedupe_strings(topic_filter)
        by_slug = {t.slug: t for t in resolved_topics}
        unknown = [slug for slug in wanted if slug not in by_slug]
        if unknown:
            raise ValueError(f"Unknown topic slug(s) in topic filter: {', '.join(unknown)}.")
        resolved_topics = [by_slug[slug] for slug in wanted]

    env_top_n = _env_int("RADAR_TOP_N")
    env_general_top_n = _env_int("RADAR_GENERAL_TOP_N")
    env_lookback = _env_int("RADAR_LOOKBACK_DAYS")
    env_created = _env_int("RADAR_CREATED_WITHIN_DAYS")
    env_fallback_created = _env_int("RADAR_FALLBACK_CREATED_DAYS")
    env_min_stars = _env_int("RADAR_MIN_STARS")
    env_per_topic = _env_int("RADAR_PER_TOPIC_LIMIT")
    env_cooldown = _env_int("RADAR_COOLDOWN_DAYS")
    env_hands_on = _env_bool("RADAR_HANDS_ON_ONLY")

    resolved_top_n = top_n if top_n is not None else (env_top_n if env_top_n is not None else 10)
    resolved_general_top_n = (
        general_top_n
        if general_top_n is not None
        else (env_general_top_n if env_general_top_n is not None else 20)
    )
    resolved_lookback = (
        lookback_days
        if lookback_days is not None
        else (env_lookback if env_lookback is not None else 0)
    )
    resolved_created_within = (
        created_within_days
        if created_within_days is not None
        else (env_created if env_created is not None else 30)
    )
    resolved_fallback_created = (
        fallback_created_days
        if fallback_created_days is not None
        else (env_fallback_created if env_fallback_created is not None else 90)
    )
    resolved_min_stars = (
        min_stars
        if min_stars is not None
        else (env_min_stars if env_min_stars is not None else 10)
    )
    resolved_sort = (
        sort_by
        if sort_by is not None
        else (os.environ.get("RADAR_SORT_BY", "").strip().lower() or "hype")
    )
    resolved_per_topic = (
        per_topic_limit
        if per_topic_limit is not None
        else (env_per_topic if env_per_topic is not None else 40)
    )
    resolved_cooldown = (
        cooldown_days
        if cooldown_days is not None
        else (env_cooldown if env_cooldown is not None else 30)
    )
    resolved_hands_on = (
        hands_on_only
        if hands_on_only is not None
        else (env_hands_on if env_hands_on is not None else True)
    )

    if not resolved_topics:
        raise ValueError("At least one topic must be configured.")
    if resolved_top_n < 1:
        raise ValueError("top_n must be >= 1.")
    if resolved_general_top_n < 0:
        raise ValueError("general_top_n must be >= 0.")
    if resolved_lookback < 0:
        raise ValueError("lookback_days must be >= 0.")
    if resolved_created_within is not None and resolved_created_within < 0:
        raise ValueError("created_within_days must be >= 0.")
    if resolved_fallback_created is not None and resolved_fallback_created < 0:
        raise ValueError("fallback_created_days must be >= 0.")
    if resolved_min_stars < 0:
        raise ValueError("min_stars must be >= 0.")
    if resolved_sort not in VALID_SORT_MODES:
        raise ValueError(f"sort_by must be one of {VALID_SORT_MODES}, got {resolved_sort!r}.")
    if not (1 <= resolved_per_topic <= 100):
        raise ValueError("per_topic_limit must be between 1 and 100.")
    if resolved_cooldown < 0:
        raise ValueError("cooldown_days must be >= 0.")
    if inter_topic_delay < 0:
        raise ValueError("inter_topic_delay must be >= 0.")

    github_token = os.environ.get("GITHUB_TOKEN", "").strip() or None
    telegram_bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip() or None
    telegram_chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip() or None
    resolved_history = history_path if history_path is not None else DEFAULT_HISTORY_FILE
    env_forum_path = os.environ.get("RADAR_FORUM_TOPICS_PATH", "").strip()
    resolved_forum_path = (
        forum_topics_path
        if forum_topics_path is not None
        else (Path(env_forum_path) if env_forum_path else DEFAULT_FORUM_TOPICS_FILE)
    )

    return RadarConfig(
        topics=tuple(resolved_topics),
        top_n=resolved_top_n,
        lookback_days=resolved_lookback,
        created_within_days=resolved_created_within,
        fallback_created_days=resolved_fallback_created,
        min_stars=resolved_min_stars,
        sort_by=resolved_sort,
        per_topic_limit=resolved_per_topic,
        cooldown_days=resolved_cooldown,
        include_forks=include_forks,
        hands_on_only=resolved_hands_on,
        history_path=resolved_history,
        use_history=use_history,
        per_topic_mode=per_topic_mode,
        general_top_n=resolved_general_top_n,
        general_only=general_only,
        forum_topics_path=resolved_forum_path,
        auto_create_topics=auto_create_topics,
        inter_topic_delay=inter_topic_delay,
        dry_run=dry_run,
        github_token=github_token,
        telegram_bot_token=telegram_bot_token,
        telegram_chat_id=telegram_chat_id,
    )

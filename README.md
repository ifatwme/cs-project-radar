# CS Project Radar

Automated GitHub repository radar that discovers top Computer Science open-source projects across curated CS topics and posts an **overall Top 20 digest to the General topic** plus a **Top 10 digest per CS topic** into dedicated Telegram Forum Topics (or a single combined digest with `--combined`).

## Features

- **Newly Created & Hyped Discovery**: Searches for repositories **created within the last 30 days** (`--created-within-days 30`, automatically widening to `90` days for niche topics if fewer than 10 repos exist) and ranks them by **star velocity** (`🔥 stars/day`) so fresh breakout projects rise above old incumbents.
- **Hands-On Code Filter**: Automatically excludes awesome-lists, roadmaps, handbooks, interview prep repos, and markdown-only repositories (`--include-non-code` disables) so every topic stays focused on real, buildable software projects.
- **General Topic Top 20 + 18 CS & Engineering Topics**: By default, posts the Top 20 overall newly hyped repositories across all configured topics into your forum group's **General** topic, and posts Top 10 digests into dedicated forum threads for 18 hands-on topics (`Machine Learning`, `LLM`, `AI Agents`, `Computer Vision`, `MLOps & Deep Learning`, `Data Science`, `Data Engineering`, `Software Engineering`, `Developer Tools`, `DevOps & Cloud`, `Distributed Systems`, `Databases`, `Cybersecurity`, `Compilers`, `Operating Systems`, `Algorithms`, `Robotics & Embodied AI`, `Self-Hosted Apps`).
- **Auto-Managed Telegram Forum Topics**: Automatically creates missing forum topics via `createForumTopic` and persists `slug -> message_thread_id` in `data/forum_topics.json` so subsequent runs post cleanly into the same threads.
- **Cross-Topic & Historical Deduplication**: Avoids repeating the same repository across topics in the same run and tracks posted repos in `data/posted_history.json` (by both `full_name` and `repo_id`) with a configurable cooldown window (`--cooldown-days`, default `30`).
- **Zero Third-Party Runtime Dependencies**: Pure Python 3.11+ standard library—works cleanly locally and in GitHub Actions without `pip install`.
- **GitHub Actions Cron**: Runs automatically on a daily schedule (adjustable to weekly) and commits updated history and forum topic mappings back to your repository.

## Project Layout

```text
cs-project-radar/
├── .github/workflows/
│   ├── ci.yml                 # Unit tests on push / pull_request
│   └── radar.yml              # Scheduled + manual Telegram digest job
├── config/
│   └── topics.json            # Curated CS GitHub topics & forum labels
├── data/
│   ├── forum_topics.json      # Persisted Telegram forum topic thread IDs
│   └── posted_history.json    # Tracks posted repos and timestamps
├── src/cs_project_radar/
│   ├── cli.py                 # CLI flags & pipeline orchestration
│   ├── config.py              # .env, topics.json, and env overrides
│   ├── formatter.py           # Telegram HTML digest formatter
│   ├── forum_topics.py        # Forum topic thread ID store
│   ├── github_client.py       # GitHub Search API client & ranking
│   ├── history.py             # Atomic JSON history store & cooldown logic
│   ├── models.py              # Dataclasses
│   └── telegram_client.py     # Telegram Bot API client (sendMessage / createForumTopic)
├── tests/                     # Unit tests (mocked HTTP, offline safe)
├── .dockerignore
├── .env.example
├── Dockerfile                 # Multi-stage targets: cli, scheduler, test
├── Makefile                   # Convenience shortcuts for Docker workflows
├── docker-compose.yml         # Services: radar-scheduler, radar-once, radar-tests
└── pyproject.toml
```

## 1. Telegram Group / Channel & Bot Setup

1. Open [@BotFather](https://t.me/BotFather) on Telegram, run `/newbot`, and copy your **Bot Token** (`TELEGRAM_BOT_TOKEN`).
2. Add your bot as an **Administrator** to your Telegram forum supergroup (or channel):
   - For a **Forum Supergroup**: grant **Manage Topics** (and **Post Messages** / **Delete Messages** as needed) so the bot can auto-create and post into per-topic threads.
   - For a **Channel**: grant **Post Messages** and run with `--combined`.
3. Set `TELEGRAM_CHAT_ID`:
   - For forum supergroups and private chats, use the **numeric supergroup ID** (e.g., `-1001234567890`). Some supergroups return `403 Forbidden` if addressed by `@username`, whereas numeric `-100...` works reliably.
   - For public channels, `@your_channel_username` or the numeric `-100...` ID both work.

## 2. Local Setup & Usage

Requires Python 3.11+.

```bash
cp .env.example .env
# Edit .env with your TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, and optional GITHUB_TOKEN
```

Preview digests without posting to Telegram or modifying state files:

```bash
PYTHONPATH=src python3 -m cs_project_radar --dry-run
```

Post the per-topic Top 10 digests to your Telegram forum topics:

```bash
PYTHONPATH=src python3 -m cs_project_radar
```

Useful CLI flags:

- `--top 10` — Number of repositories per topic digest (default: `10`).
- `--general-top 20` — Number of top overall CS repositories to post in the **General** topic (default: `20`; `0` disables).
- `--general-only` — Post only the **General** topic Top N digest and skip per-topic threads.
- `--no-general` — Disable posting to the **General** topic.
- `--combined` — Send a single combined Top N digest across all topics instead of General + per-topic forum threads.
- `--topics "llm,compilers,database"` — Override `config/topics.json`.
- `--topic-filter "ai-agents,data-science,data-engineering"` — Run only a subset of slugs from `config/topics.json` while keeping their forum labels and multi-tag `query_topics`.
- `--include-non-code` — Include awesome-lists, roadmaps, handbooks, and markdown-only repos.
- `--created-within-days 30` — Primary discovery window for newly created repositories (default: `30`; `0` disables).
- `--fallback-created-days 90` — Wider creation window used automatically if a niche topic has fewer than `--top` repos (default: `90`; `0` disables).
- `--sort hype` — Ranking mode: `hype` (stars/day velocity, default) or `stars` (total stars).
- `--min-stars 10` — Minimum star threshold (default: `10`).
- `--lookback-days 0` — Optional filter requiring push activity within N days (default: `0`, disabled).
- `--cooldown-days 30` — Days before a posted repo can be featured again (`0` = never repost).
- `--forum-topics-file data/forum_topics.json` — Path to persisted Telegram forum thread IDs.
- `--no-auto-create-topics` — Do not auto-create missing Telegram forum topics.
- `--no-history` — Ignore and skip updating `data/posted_history.json`.
- `--mock-input path/to/repos.json` — Test formatting/filtering offline using a sample GitHub Search JSON file.

## 3. Docker & Docker Compose (Containerized Deployment)

The repository is containerized with a multi-stage, non-root [Dockerfile](Dockerfile) (`cli`, `scheduler`, and `test` targets) and [docker-compose.yml](docker-compose.yml):

- **`radar-scheduler`** (default): long-running daily scheduler container (`RADAR_SCHEDULE_UTC=09:00`, optional `RADAR_INTERVAL_HOURS`, `RADAR_RUN_ON_START=false`) with a Docker `HEALTHCHECK`.
- **`radar-once`** (`manual` profile): one-shot CLI container for ad-hoc runs or `--dry-run`.
- **`radar-tests`** (`test` profile): runs the offline unit test suite inside a container.

Both `./config` (read-only) and `./data` (`posted_history.json` and `forum_topics.json`) are bind-mounted into the containers so state persists across restarts and `.env` is never baked into the image.

```bash
# Start the background daily scheduler container
docker compose up -d --build

# View scheduler logs or container health
docker compose logs -f radar-scheduler
docker compose ps

# Run a one-shot dry run or live post using the CLI container
docker compose --profile manual run --rm radar-once --dry-run
docker compose --profile manual run --rm radar-once --general-only --verbose

# Run unit tests inside the test container
docker compose --profile test run --rm radar-tests
```

Equivalent `Makefile` shortcuts are available (`make up`, `make down`, `make logs`, `make dry-run`, `make run`, `make test`).

## 4. GitHub Actions Automation

1. In your GitHub repository, open **Settings -> Secrets and variables -> Actions** and add:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID` (use your numeric `-100...` chat ID for forum supergroups)
   *(GitHub Actions automatically provides `GITHUB_TOKEN`.)*
2. Go to **Actions -> CS Project Radar -> Run workflow** to trigger a manual test (`dry_run: true` first to preview output in workflow logs).
3. Edit `.github/workflows/radar.yml` to change the cron schedule (e.g., `0 9 * * 1` for weekly Mondays at 09:00 UTC) and `config/topics.json` to customize your CS topics or labels.

## Running Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

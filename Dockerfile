FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

RUN groupadd --system --gid 1000 radar \
    && useradd --system --uid 1000 --gid radar --home-dir /app --shell /usr/sbin/nologin radar

WORKDIR /app

COPY --chown=radar:radar pyproject.toml ./
COPY --chown=radar:radar src ./src
COPY --chown=radar:radar config ./config
COPY --chown=radar:radar data ./data

USER radar

FROM base AS cli
ENTRYPOINT ["python", "-m", "cs_project_radar"]

FROM base AS scheduler
ENV RADAR_SCHEDULE_UTC=09:00 \
    RADAR_RUN_ON_START=false \
    RADAR_HEARTBEAT_PATH=/tmp/radar_heartbeat

HEALTHCHECK --interval=60s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import pathlib, time; p = pathlib.Path('/tmp/radar_heartbeat'); assert p.exists() and (time.time() - float(p.read_text().strip())) < 180"

ENTRYPOINT ["python", "-m", "cs_project_radar.scheduler"]

FROM base AS test
COPY --chown=radar:radar tests ./tests
ENTRYPOINT ["python", "-m", "unittest", "discover", "-s", "tests", "-v"]

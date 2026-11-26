"""Container-friendly daily/interval scheduler for CS Project Radar."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import signal
import sys
import threading
import time
from typing import Callable, Sequence

from .cli import main as cli_main
from .config import load_dotenv

logger = logging.getLogger(__name__)

DEFAULT_HEARTBEAT_PATH = Path("/tmp/radar_heartbeat")


def parse_schedule_time(raw: str) -> tuple[int, int]:
    """Parse a 24-hour UTC HH:MM time string into (hour, minute)."""
    cleaned = raw.strip()
    if ":" not in cleaned:
        raise ValueError(f"Schedule time must be HH:MM (UTC), got {raw!r}.")
    hour_str, minute_str = cleaned.split(":", 1)
    if not (hour_str.isdigit() and minute_str.isdigit()):
        raise ValueError(f"Schedule time must be HH:MM (UTC), got {raw!r}.")
    hour = int(hour_str)
    minute = int(minute_str)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Schedule time out of range (00:00-23:59), got {raw!r}.")
    return hour, minute


def seconds_until_next_run(
    now: datetime,
    *,
    schedule_utc: str = "09:00",
    interval_hours: float | None = None,
) -> float:
    """Compute seconds to wait until the next scheduled run."""
    if interval_hours is not None:
        if interval_hours <= 0:
            raise ValueError(f"interval_hours must be > 0, got {interval_hours!r}.")
        return float(interval_hours) * 3600.0

    current = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    hour, minute = parse_schedule_time(schedule_utc)
    target = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= current:
        target += timedelta(days=1)
    return max((target - current).total_seconds(), 1.0)


def write_heartbeat(path: Path, now_ts: float | None = None) -> None:
    """Write the current epoch timestamp to a heartbeat file for container healthchecks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ts = time.time() if now_ts is None else now_ts
    path.write_text(f"{ts:.3f}\n", encoding="utf-8")


def _parse_bool_env(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"Environment variable {name} must be a boolean, got {raw!r}.")


def _parse_optional_float_env(name: str) -> float | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be numeric, got {raw!r}.") from exc
    if value <= 0:
        raise ValueError(f"Environment variable {name} must be > 0, got {raw!r}.")
    return value


def _execute_once(run_fn: Callable[[Sequence[str] | None], int], heartbeat_path: Path) -> None:
    write_heartbeat(heartbeat_path)
    try:
        rc = run_fn([])
        if rc != 0:
            logger.error("Scheduled radar run exited with code %d.", rc)
    except Exception:
        logger.exception("Scheduled radar run raised an unexpected exception.")
    finally:
        write_heartbeat(heartbeat_path)


def run_scheduler(
    *,
    schedule_utc: str = "09:00",
    interval_hours: float | None = None,
    run_on_start: bool = False,
    heartbeat_path: Path = DEFAULT_HEARTBEAT_PATH,
    heartbeat_interval: float = 60.0,
    run_fn: Callable[[Sequence[str] | None], int] = cli_main,
    stop_event: threading.Event | None = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> int:
    """Run the periodic radar loop until stop_event is signaled."""
    if interval_hours is None:
        parse_schedule_time(schedule_utc)
    elif interval_hours <= 0:
        raise ValueError("interval_hours must be > 0.")

    event = stop_event or threading.Event()
    write_heartbeat(heartbeat_path)

    if run_on_start and not event.is_set():
        logger.info("RADAR_RUN_ON_START enabled; running CS Project Radar immediately.")
        _execute_once(run_fn, heartbeat_path)

    while not event.is_set():
        wait_total = seconds_until_next_run(
            now_fn(),
            schedule_utc=schedule_utc,
            interval_hours=interval_hours,
        )
        logger.info("Next CS Project Radar run in %.0f seconds.", wait_total)
        remaining = wait_total
        while remaining > 0 and not event.is_set():
            chunk = min(remaining, max(heartbeat_interval, 1.0))
            if event.wait(timeout=chunk):
                break
            write_heartbeat(heartbeat_path)
            remaining -= chunk

        if event.is_set():
            break

        logger.info("Starting scheduled CS Project Radar run.")
        _execute_once(run_fn, heartbeat_path)

    logger.info("Scheduler stopping cleanly.")
    return 0


def main() -> int:
    """Container scheduler entrypoint."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [scheduler] %(message)s",
    )
    load_dotenv(Path(".env"))

    try:
        schedule_utc = os.environ.get("RADAR_SCHEDULE_UTC", "09:00").strip() or "09:00"
        interval_hours = _parse_optional_float_env("RADAR_INTERVAL_HOURS")
        run_on_start = _parse_bool_env("RADAR_RUN_ON_START", default=False)
        hb_raw = os.environ.get("RADAR_HEARTBEAT_PATH", "").strip()
        heartbeat_path = Path(hb_raw) if hb_raw else DEFAULT_HEARTBEAT_PATH
    except ValueError as exc:
        logger.error("Invalid scheduler configuration: %s", exc)
        return 2

    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: object) -> None:
        logger.info("Received signal %d; shutting down.", signum)
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    return run_scheduler(
        schedule_utc=schedule_utc,
        interval_hours=interval_hours,
        run_on_start=run_on_start,
        heartbeat_path=heartbeat_path,
        stop_event=stop_event,
    )


if __name__ == "__main__":
    sys.exit(main())

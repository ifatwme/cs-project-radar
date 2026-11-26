"""Tests for the pure-Python Docker container scheduler."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import tempfile
import threading
import unittest

from cs_project_radar.scheduler import (
    parse_schedule_time,
    run_scheduler,
    seconds_until_next_run,
    write_heartbeat,
)


class TestScheduler(unittest.TestCase):
    def test_parse_schedule_time_valid_and_invalid(self) -> None:
        self.assertEqual(parse_schedule_time("09:00"), (9, 0))
        self.assertEqual(parse_schedule_time("23:59"), (23, 59))
        for bad in ("24:00", "09:60", "0900", "ab:cd", "-1:00"):
            with self.assertRaises(ValueError):
                parse_schedule_time(bad)

    def test_seconds_until_next_run_daily_and_interval(self) -> None:
        morning = datetime(2026, 11, 26, 8, 30, 0, tzinfo=timezone.utc)
        self.assertEqual(seconds_until_next_run(morning, schedule_utc="09:00"), 1800.0)

        later = datetime(2026, 11, 26, 9, 15, 0, tzinfo=timezone.utc)
        self.assertEqual(
            seconds_until_next_run(later, schedule_utc="09:00"),
            23 * 3600 + 45 * 60,
        )

        self.assertEqual(seconds_until_next_run(later, interval_hours=6.0), 6 * 3600.0)
        with self.assertRaises(ValueError):
            seconds_until_next_run(later, interval_hours=0.0)

    def test_write_heartbeat_and_run_scheduler_on_start(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            hb_path = Path(tmpdir) / "hb"
            write_heartbeat(hb_path, now_ts=1234567.5)
            self.assertEqual(float(hb_path.read_text(encoding="utf-8").strip()), 1234567.5)

            stop_event = threading.Event()
            calls: list[int] = []

            def fake_run(_argv) -> int:
                calls.append(1)
                stop_event.set()
                return 0

            rc = run_scheduler(
                schedule_utc="09:00",
                run_on_start=True,
                heartbeat_path=hb_path,
                run_fn=fake_run,
                stop_event=stop_event,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(len(calls), 1)
            self.assertTrue(hb_path.exists())

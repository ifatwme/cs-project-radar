"""Tests for the Telegram Bot API client."""

from __future__ import annotations

import io
import json
import unittest
from urllib.error import HTTPError

from cs_project_radar.telegram_client import TelegramAPIError, TelegramClient


class _FakeTelegramResponse:
    def __init__(self, payload: dict) -> None:
        self._data = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> _FakeTelegramResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class TestTelegramClient(unittest.TestCase):
    def test_send_message_with_thread_id_and_create_forum_topic(self) -> None:
        captured: list[dict] = []

        def fake_urlopen(request, timeout=15.0):
            body = json.loads(request.data.decode("utf-8"))
            captured.append({"url": request.full_url, "body": body})
            if request.full_url.endswith("/createForumTopic"):
                return _FakeTelegramResponse({"ok": True, "result": {"message_thread_id": 555}})
            return _FakeTelegramResponse({"ok": True, "result": {"message_id": 7}})

        client = TelegramClient(
            bot_token="12345:secret-bot-token",
            chat_id="-100123456",
            urlopen_fn=fake_urlopen,
            sleep_fn=lambda _: None,
        )
        thread_id = client.create_forum_topic("Machine Learning")
        self.assertEqual(thread_id, 555)
        self.assertEqual(
            captured[0]["url"],
            "https://api.telegram.org/bot12345:secret-bot-token/createForumTopic",
        )
        self.assertEqual(
            captured[0]["body"],
            {"chat_id": "-100123456", "name": "Machine Learning"},
        )

        res = client.send_digest(["<b>Digest</b>"], message_thread_id=thread_id)
        self.assertEqual(len(res), 1)
        self.assertEqual(captured[1]["body"]["chat_id"], "-100123456")
        self.assertEqual(captured[1]["body"]["message_thread_id"], 555)
        self.assertEqual(captured[1]["body"]["parse_mode"], "HTML")
        self.assertTrue(captured[1]["body"]["disable_web_page_preview"])

    def test_retry_on_429_and_token_redaction_on_failure(self) -> None:
        calls = {"count": 0}
        token = "99999:VERY_SECRET_TOKEN"

        def flaky_urlopen(request, timeout=15.0):
            calls["count"] += 1
            if calls["count"] == 1:
                raise HTTPError(
                    url=request.full_url,
                    code=429,
                    msg="Too Many Requests",
                    hdrs={},
                    fp=io.BytesIO(b'{"ok": false, "parameters": {"retry_after": 1}}'),
                )
            return _FakeTelegramResponse({"ok": True, "result": {"message_id": 8}})

        client = TelegramClient(
            bot_token=token,
            chat_id="-10012345",
            urlopen_fn=flaky_urlopen,
            sleep_fn=lambda _: None,
        )
        res = client.send_message("hello")
        self.assertTrue(res["ok"])
        self.assertEqual(calls["count"], 2)

        def fail_urlopen(request, timeout=15.0):
            raise HTTPError(
                url=request.full_url,
                code=401,
                msg="Unauthorized",
                hdrs={},
                fp=io.BytesIO(f"bad token {token}".encode("utf-8")),
            )

        bad_client = TelegramClient(
            bot_token=token,
            chat_id="-10012345",
            urlopen_fn=fail_urlopen,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(TelegramAPIError) as ctx:
            bad_client.create_forum_topic("LLM")
        self.assertNotIn(token, str(ctx.exception))
        self.assertIn("[REDACTED]", str(ctx.exception))

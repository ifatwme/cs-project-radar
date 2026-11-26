"""Telegram Bot API client for CS Project Radar."""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class TelegramAPIError(RuntimeError):
    """Raised when sending a message or managing forum topics via Telegram Bot API fails."""


def _redact_token(text: str, token: str) -> str:
    if not token:
        return text
    return text.replace(token, "[REDACTED]")


class TelegramClient:
    """Minimal zero-dependency client for Telegram Bot API."""

    def __init__(
        self,
        *,
        bot_token: str,
        chat_id: str,
        timeout: float = 15.0,
        max_retries: int = 3,
        sleep_fn: Callable[[float], None] = time.sleep,
        urlopen_fn: Callable[..., Any] = urlopen,
    ) -> None:
        if not bot_token.strip():
            raise ValueError("bot_token must not be empty.")
        if not chat_id.strip():
            raise ValueError("chat_id must not be empty.")
        self.bot_token = bot_token.strip()
        self.chat_id = chat_id.strip()
        self.timeout = timeout
        self.max_retries = max_retries
        self._sleep = sleep_fn
        self._urlopen = urlopen_fn

    def _post_json(self, method: str, data: dict[str, Any]) -> dict[str, Any]:
        """POST JSON to a Telegram Bot API method with 429/5xx retry and token redaction."""
        url = f"https://api.telegram.org/bot{self.bot_token}/{method}"
        body = json.dumps(data).encode("utf-8")

        for attempt in range(self.max_retries + 1):
            request = Request(
                url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with self._urlopen(request, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                if not isinstance(payload, dict) or not payload.get("ok"):
                    description = _redact_token(
                        str(payload.get("description") if isinstance(payload, dict) else payload),
                        self.bot_token,
                    )
                    raise TelegramAPIError(f"Telegram API {method} rejected request: {description}")
                return payload
            except HTTPError as exc:
                raw_body = ""
                try:
                    raw_body = exc.read().decode("utf-8", errors="replace")
                except Exception:
                    pass
                safe_body = _redact_token(raw_body, self.bot_token)

                if exc.code == 429 and attempt < self.max_retries:
                    retry_after = 1.0
                    try:
                        err_json = json.loads(raw_body)
                        retry_after = float(
                            err_json.get("parameters", {}).get("retry_after", 1.0)
                        )
                    except Exception:
                        pass
                    self._sleep(min(max(retry_after, 0.0), 35.0))
                    continue

                if 500 <= exc.code < 600 and attempt < self.max_retries:
                    self._sleep(float(attempt + 1))
                    continue

                raise TelegramAPIError(
                    f"Telegram API {method} HTTP {exc.code}: {safe_body[:300]}"
                ) from exc
            except URLError as exc:
                if attempt < self.max_retries:
                    self._sleep(float(attempt + 1))
                    continue
                reason = _redact_token(str(exc.reason), self.bot_token)
                raise TelegramAPIError(f"Network error calling Telegram API {method}: {reason}") from exc

        raise TelegramAPIError(f"Failed to call Telegram API {method} after retries.")

    def create_forum_topic(self, name: str) -> int:
        """Create a forum topic in the configured supergroup and return its message_thread_id."""
        clean_name = name.strip()[:128]
        if not clean_name:
            raise ValueError("Forum topic name must not be empty.")
        payload = self._post_json(
            "createForumTopic",
            {
                "chat_id": self.chat_id,
                "name": clean_name,
            },
        )
        result = payload.get("result") or {}
        if "message_thread_id" not in result:
            raise TelegramAPIError("Telegram createForumTopic response missing message_thread_id.")
        return int(result["message_thread_id"])

    def send_message(
        self,
        text: str,
        *,
        parse_mode: str = "HTML",
        disable_web_page_preview: bool = True,
        message_thread_id: int | None = None,
    ) -> dict[str, Any]:
        """Send a single message to the configured Telegram chat or forum topic."""
        body: dict[str, Any] = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": disable_web_page_preview,
        }
        if message_thread_id is not None:
            body["message_thread_id"] = int(message_thread_id)
        return self._post_json("sendMessage", body)

    def send_digest(
        self,
        messages: Sequence[str],
        *,
        message_thread_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Send one or more digest message chunks in order."""
        responses: list[dict[str, Any]] = []
        for message in messages:
            responses.append(self.send_message(message, message_thread_id=message_thread_id))
        return responses

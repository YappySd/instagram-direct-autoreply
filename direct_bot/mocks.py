"""Заглушки Instagram Graph API и Telegram Bot API для демо и тестов.

Отвечают в том же формате, что настоящие сервисы, и запоминают всё, что
им отправили. Подключаются через httpx.MockTransport, код сервиса не меняется.
"""

from __future__ import annotations

import itertools
import json
import logging

import httpx

log = logging.getLogger("demo")


class FakeInstagram:
    def __init__(self, profiles: dict[str, dict] | None = None, fail_times: int = 0):
        self.sent: list[dict] = []
        self.profiles = profiles or {}
        self._ids = itertools.count(1)
        self.fail_times = fail_times  # сколько первых запросов ответить 500

    def handler(self, request: httpx.Request) -> httpx.Response:
        if not request.headers.get("Authorization", "").startswith("Bearer "):
            return httpx.Response(401, json={"error": {"message": "Invalid OAuth access token", "code": 190}})
        if self.fail_times:
            self.fail_times -= 1
            return httpx.Response(500, json={"error": {"message": "Temporary error", "code": 2}})
        path = request.url.path
        if request.method == "POST" and path.endswith("/messages"):
            body = json.loads(request.content)
            text = body["message"].get("text", "")
            if len(text.encode()) > 1000:
                return httpx.Response(400, json={"error": {"message": "Message too long", "code": 100}})
            mid = f"m_bot_{next(self._ids)}"
            self.sent.append({**body, "message_id": mid})
            buttons = [q["title"] for q in body["message"].get("quick_replies", [])]
            log.info("[Instagram demo] → %s: %s%s", body["recipient"]["id"], text, f"  {buttons}" if buttons else "")
            return httpx.Response(200, json={"recipient_id": body["recipient"]["id"], "message_id": mid})
        if request.method == "GET":
            igsid = path.rsplit("/", 1)[-1]
            if igsid in self.profiles:
                return httpx.Response(200, json={"id": igsid, **self.profiles[igsid]})
            return httpx.Response(400, json={"error": {"message": "Unsupported get request", "code": 100}})
        return httpx.Response(404, json={"error": {"message": "Unknown path", "code": 803}})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def texts_to(self, igsid: str) -> list[str]:
        return [m["message"]["text"] for m in self.sent if m["recipient"]["id"] == igsid]


class FakeTelegram:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self._ids = itertools.count(100)

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        payload = json.loads(request.content or b"{}")
        self.calls.append((method, payload))
        if method == "sendMessage":
            log.info("[Telegram demo]\n%s", payload["text"])
        if method == "sendMessage":
            result = {"message_id": next(self._ids), "chat": {"id": payload["chat_id"]}, "text": payload["text"]}
        else:
            result = True
        return httpx.Response(200, json={"ok": True, "result": result})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    @property
    def messages(self) -> list[dict]:
        return [p for m, p in self.calls if m == "sendMessage"]

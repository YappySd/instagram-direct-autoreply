"""Клиент Instagram Messaging API (Instagram API with Instagram Login).

Документация Meta: POST https://graph.instagram.com/<версия>/<IG_ID>/messages,
тело {"recipient": {"id": IGSID}, "message": {...}}, токен в заголовке
Authorization: Bearer. Текст не длиннее 1000 байт в UTF-8, быстрых ответов
не больше 13, заголовок кнопки обрезается после 20 символов.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

log = logging.getLogger(__name__)

MAX_TEXT_BYTES = 1000
MAX_QUICK_REPLIES = 13
MAX_QR_TITLE = 20


class GraphError(Exception):
    def __init__(self, status: int, message: str, code: int | None = None, subcode: int | None = None):
        super().__init__(f"Graph API {status}: {message} (code={code}, subcode={subcode})")
        self.status, self.code, self.subcode = status, code, subcode


def split_text(text: str, limit: int = MAX_TEXT_BYTES) -> list[str]:
    """Режет длинный текст на части до `limit` байт, по возможности по абзацам и словам."""
    if len(text.encode()) <= limit:
        return [text]
    parts: list[str] = []
    current = ""
    for word in text.replace("\n", "\n ").split(" "):
        candidate = f"{current} {word}" if current else word
        if len(candidate.encode()) <= limit:
            current = candidate
            continue
        if current:
            parts.append(current.strip())
        while len(word.encode()) > limit:  # одно огромное «слово», например ссылка
            cut = limit
            while len(word[:cut].encode()) > limit:
                cut -= 1
            parts.append(word[:cut])
            word = word[cut:]
        current = word
    if current.strip():
        parts.append(current.strip())
    return parts


class InstagramClient:
    def __init__(
        self,
        access_token: str,
        account_id: str = "me",
        api_version: str = "v26.0",
        base_url: str = "https://graph.instagram.com",
        http: httpx.AsyncClient | None = None,
        retries: int = 3,
    ):
        self._token = access_token
        self._base = f"{base_url.rstrip('/')}/{api_version}"
        self._account = account_id or "me"
        self._http = http or httpx.AsyncClient(timeout=15)
        self._retries = retries

    async def send(
        self,
        igsid: str,
        text: str,
        quick_replies: list[tuple[str, str]] | None = None,
        tag: str | None = None,
    ) -> list[str]:
        """Отправляет текст (и быстрые ответы к последней части). Возвращает message_id."""
        quick_replies = quick_replies or []
        if len(quick_replies) > MAX_QUICK_REPLIES:
            raise ValueError(f"не больше {MAX_QUICK_REPLIES} быстрых ответов")
        parts = split_text(text)
        ids: list[str] = []
        for i, part in enumerate(parts):
            message: dict = {"text": part}
            if quick_replies and i == len(parts) - 1:
                message["quick_replies"] = [
                    {"content_type": "text", "title": title[:MAX_QR_TITLE], "payload": payload}
                    for title, payload in quick_replies
                ]
            body: dict = {"recipient": {"id": igsid}, "message": message}
            if tag:
                body["messaging_type"] = "MESSAGE_TAG"
                body["tag"] = tag
            data = await self._request("POST", f"/{self._account}/messages", json=body)
            ids.append(data["message_id"])
        return ids

    async def get_profile(self, igsid: str) -> dict:
        """Имя и @username клиента (User Profile API). Ошибку не пробрасываем выше."""
        try:
            return await self._request("GET", f"/{igsid}", params={"fields": "name,username"})
        except (GraphError, httpx.HTTPError) as exc:
            log.warning("Профиль %s не получен: %s", igsid, exc)
            return {}

    async def _request(self, method: str, path: str, **kwargs) -> dict:
        headers = {"Authorization": f"Bearer {self._token}"}
        delay = 1.0
        for attempt in range(1, self._retries + 1):
            try:
                resp = await self._http.request(method, self._base + path, headers=headers, **kwargs)
            except httpx.TransportError:
                if attempt == self._retries:
                    raise
                await asyncio.sleep(delay)
                delay *= 2
                continue
            if resp.status_code < 400:
                return resp.json()
            if (resp.status_code == 429 or resp.status_code >= 500) and attempt < self._retries:
                await asyncio.sleep(delay)
                delay *= 2
                continue
            raise _graph_error(resp)
        raise RuntimeError("unreachable")


def _graph_error(resp: httpx.Response) -> GraphError:
    try:
        err = resp.json().get("error", {})
    except ValueError:
        err = {}
    return GraphError(resp.status_code, err.get("message", resp.text[:200]), err.get("code"), err.get("error_subcode"))

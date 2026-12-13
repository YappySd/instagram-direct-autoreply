"""Уведомления менеджерам в Telegram: новая заявка и «клиент ждёт человека»."""

from __future__ import annotations

import html
import logging

import httpx

from direct_bot.extract import format_phone
from direct_bot.models import Lead

log = logging.getLogger(__name__)

INTEREST_NAMES = {
    "price": "ціни",
    "delivery": "доставка",
    "stock": "наявність",
    "hours": "графік",
    "payment": "оплата",
    "returns": "повернення",
}
DIRECTION_ICONS = {"in": "👤", "bot": "🤖", "human": "🙋"}


class TelegramNotifier:
    def __init__(
        self,
        token: str,
        chat_id: str,
        http: httpx.AsyncClient | None = None,
        base_url: str = "https://api.telegram.org",
    ):
        self._url = f"{base_url}/bot{token}"
        self._chat_id = chat_id
        self._http = http or httpx.AsyncClient(timeout=15)

    async def call(self, method: str, **payload) -> dict:
        resp = await self._http.post(f"{self._url}/{method}", json=payload)
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method}: {data.get('description')}")
        return data["result"]

    async def send(self, text: str, buttons: list[tuple[str, str]] | None = None) -> dict:
        payload: dict = {"chat_id": self._chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in buttons]]}
        return await self.call("sendMessage", **payload)

    async def notify_lead(self, lead: Lead, history: list[tuple[str, str]]) -> None:
        who = f"@{lead.username}" if lead.username else f"IGSID {lead.igsid}"
        lines = [
            f"🛒 <b>Нова заявка з Instagram Direct</b> #{lead.id}",
            "",
            f"👤 {_esc(lead.name)} · {_esc(who)}",
            f"📞 <code>{format_phone(lead.phone)}</code>",
            f"📝 {_esc(lead.want)}",
        ]
        if lead.interests:
            lines.append("🔎 Питав: " + ", ".join(INTEREST_NAMES.get(i, i) for i in lead.interests))
        lines += ["", _format_history(history)]
        await self.send("\n".join(lines), [("🙋 Беру діалог", f"take:{lead.igsid}")])

    async def notify_handover(
        self, igsid: str, username: str | None, reason: str, history: list[tuple[str, str]], after_hours: bool
    ) -> None:
        who = f"@{username}" if username else f"IGSID {igsid}"
        lines = [
            f"🙋 <b>Клієнт чекає менеджера</b> · {_esc(who)}",
            f"Причина: {_esc(reason)}",
        ]
        if after_hours:
            lines.append("🌙 Написав у неробочий час, бот попередив про час відповіді")
        lines += ["", _format_history(history), "", "Бот мовчить, доки ви ведете діалог. Відповідайте в Direct."]
        await self.send("\n".join(lines), [("🤖 Повернути бота", f"release:{igsid}")])

    async def answer_callback(self, callback_id: str, text: str) -> None:
        await self.call("answerCallbackQuery", callback_query_id=callback_id, text=text)

    async def mark_done(self, chat_id: int, message_id: int, original: str, note: str) -> None:
        await self.call(
            "editMessageText",
            chat_id=chat_id,
            message_id=message_id,
            text=_esc(original) + "\n\n" + note,
            parse_mode="HTML",
        )


def _esc(text: str) -> str:
    return html.escape(text, quote=False)


def _format_history(history: list[tuple[str, str]]) -> str:
    rows = []
    for direction, text in history:
        short = text if len(text) <= 120 else text[:117] + "…"
        rows.append(f"{DIRECTION_ICONS.get(direction, '•')} {_esc(short)}")
    return "<i>Останні повідомлення:</i>\n" + "\n".join(rows) if rows else ""

"""Связывает всё вместе: вебхук → диалог → ответ в Direct → заявка менеджеру."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from direct_bot import dialog
from direct_bot.graph import GraphError, InstagramClient
from direct_bot.models import Conversation, Mode, OutMessage
from direct_bot.scenarios import Scenarios
from direct_bot.sinks import LeadSink
from direct_bot.storage import Storage
from direct_bot.telegram import TelegramNotifier

log = logging.getLogger(__name__)

HUMAN_AGENT_WINDOW = timedelta(days=7)


def utcnow() -> datetime:
    return datetime.now(UTC)


class DirectBot:
    def __init__(
        self,
        scenarios: Scenarios,
        storage: Storage,
        instagram: InstagramClient,
        telegram: TelegramNotifier | None = None,
        sinks: list[LeadSink] | None = None,
        clock: Callable[[], datetime] = utcnow,
        account_id: str | None = None,
    ):
        self.sc = scenarios
        self.db = storage
        self.ig = instagram
        self.tg = telegram
        self.sinks = sinks or []
        self.clock = clock
        self.account_id = account_id

    # ---------- входящие события ----------

    async def handle_payload(self, payload: dict) -> None:
        if payload.get("object") != "instagram":
            return
        for entry in payload.get("entry", []):
            for event in entry.get("messaging", []):
                try:
                    await self.handle_event(event)
                except Exception:  # одно сломанное событие не должно ронять остальные
                    log.exception("Не удалось обработать событие %s", event)

    async def handle_event(self, event: dict) -> None:
        now = self.clock()
        message = event.get("message")
        postback = event.get("postback")

        if message and message.get("is_echo"):
            await self._handle_echo(event, now)
            return
        if not (message or postback):
            return  # прочитано, реакции и т.п.
        if message and message.get("is_deleted"):
            return

        igsid = event["sender"]["id"]
        if self.account_id and igsid == self.account_id:
            return
        mid = (message or postback).get("mid") or f"{igsid}:{event.get('timestamp')}"
        if not self.db.first_time(mid, now):
            log.info("Повтор вебхука %s, пропускаю", mid)
            return

        if postback:
            text, payload, has_attachment = postback.get("title", ""), postback.get("payload"), False
        else:
            text = message.get("text", "")
            payload = (message.get("quick_reply") or {}).get("payload")
            has_attachment = bool(message.get("attachments"))

        conv = self.db.get(igsid)
        self.db.add_message(igsid, "in", text or "[вкладення]", mid, now)
        if conv.username is None:
            profile = await self.ig.get_profile(igsid)
            conv.username = profile.get("username") or ""

        decision = dialog.handle_message(conv, text, payload, now, self.sc, has_attachment)
        await self._send_all(conv, decision.messages, now)
        self.db.save(conv)

        if decision.lead:
            decision.lead.id = self.db.add_lead(decision.lead)
            await self.deliver_lead(decision.lead)
        if decision.handover and self.tg:
            try:
                await self.tg.notify_handover(
                    igsid,
                    conv.username,
                    decision.handover,
                    self.db.history(igsid),
                    after_hours=not self.sc.is_open(now),
                )
            except Exception:
                log.exception("Не удалось уведомить менеджера о %s", igsid)
        log.info("%s [%s] %r → %s", igsid, decision.intent, text, conv.mode.value)

    async def _handle_echo(self, event: dict, now: datetime) -> None:
        """Echo приходит и на наши ответы, и на ответы менеджера из приложения Instagram.

        Свои сообщения узнаём по message_id. Всё остальное написал человек:
        бот уступает ему диалог на `human_pause_hours`.
        """
        message = event["message"]
        mid = message.get("mid", "")
        if self.db.sent_by_bot(mid) or not self.db.first_time(f"echo:{mid}", now):
            return
        igsid = event["recipient"]["id"]
        conv = self.db.get(igsid)
        self.db.add_message(igsid, "human", message.get("text", "[вкладення]"), mid, now)
        dialog.human_replied(conv, now, self.sc)
        self.db.save(conv)
        log.info("%s: менеджер ответил сам, бот молчит до %s", igsid, conv.human_until)

    # ---------- исходящие ----------

    async def _send_all(
        self, conv: Conversation, messages: list[OutMessage], now: datetime, tag: str | None = None
    ) -> None:
        for out in messages:
            if tag is None and not conv.window_open(now):
                log.warning("%s: 24-часовое окно закрыто, сообщение не отправлено", conv.igsid)
                return
            try:
                ids = await self.ig.send(conv.igsid, out.text, out.quick_replies, tag=tag)
            except GraphError:
                log.exception("Instagram не принял сообщение для %s", conv.igsid)
                return
            for mid in ids:
                self.db.add_message(conv.igsid, "bot" if tag is None else "human", out.text, mid, now)
            conv.last_bot_at = now

    async def deliver_lead(self, lead) -> None:
        if self.tg:
            try:
                await self.tg.notify_lead(lead, self.db.history(lead.igsid, limit=10))
                self.db.mark_delivered(lead.id, "telegram")
            except Exception:
                log.exception("Заявка #%s не ушла в Telegram", lead.id)
        for sink in self.sinks:
            try:
                await sink.append(lead)
                self.db.mark_delivered(lead.id, "sheet")
            except Exception:
                log.exception("Заявка #%s не записана в таблицу", lead.id)

    async def retry_undelivered(self) -> int:
        """Повторно отправляет заявки, которые не дошли до Telegram или таблицы."""
        count = 0
        for lead, tg_ok, sheet_ok in self.db.leads(undelivered_only=True):
            if not tg_ok and self.tg:
                await self.tg.notify_lead(lead, self.db.history(lead.igsid, limit=10))
                self.db.mark_delivered(lead.id, "telegram")
            if not sheet_ok:
                for sink in self.sinks:
                    await sink.append(lead)
                self.db.mark_delivered(lead.id, "sheet")
            count += 1
        return count

    # ---------- напоминания и ручное управление ----------

    async def run_followups(self) -> dict[str, int]:
        now = self.clock()
        stats = {"send": 0, "window_closed": 0}
        for conv in self.db.all_conversations():
            action = dialog.followup(conv, now, self.sc)
            if action is None:
                continue
            if action == "send":
                text = self.sc.texts["followup"].format(name=conv.name or "Вітаємо")
                buttons = [("✅ Продовжити", "LEAD"), ("❌ Ні, дякую", "MENU")]
                await self._send_all(conv, [OutMessage(text, buttons)], now)
            stats[action] += 1
            self.db.save(conv)
            log.info("%s: напоминание %s", conv.igsid, action)
        return {"sent": stats["send"], "window_closed": stats["window_closed"]}

    def release(self, igsid: str) -> Conversation:
        conv = self.db.get(igsid)
        dialog.release(conv)
        self.db.save(conv)
        return conv

    def take(self, igsid: str) -> Conversation:
        conv = self.db.get(igsid)
        dialog.human_replied(conv, self.clock(), self.sc)
        self.db.save(conv)
        return conv

    async def operator_reply(self, igsid: str, text: str) -> str:
        """Ответ менеджера через API сервиса.

        В пределах 24 часов — обычное сообщение. От 24 часов до 7 дней — с тегом
        HUMAN_AGENT (нужно разрешение Human Agent в приложении Meta). Позже писать нельзя.
        """
        now = self.clock()
        conv = self.db.get(igsid)
        if conv.last_user_at is None:
            raise PermissionError("клиент ещё не писал, Instagram не разрешает писать первым")
        age = now - conv.last_user_at
        if age >= HUMAN_AGENT_WINDOW:
            raise PermissionError("прошло больше 7 дней, ответить можно только когда клиент напишет сам")
        tag = None if conv.window_open(now) else "HUMAN_AGENT"
        dialog.human_replied(conv, now, self.sc)
        await self._send_all(conv, [OutMessage(text)], now, tag=tag)
        self.db.save(conv)
        return "HUMAN_AGENT" if tag else "standard"

    def conversations(self) -> list[dict]:
        now = self.clock()
        out = []
        for c in self.db.all_conversations():
            out.append(
                {
                    "igsid": c.igsid,
                    "username": c.username,
                    "mode": c.mode.value,
                    "name": c.name,
                    "phone": c.phone,
                    "window_open": c.window_open(now),
                    "human_until": c.human_until.isoformat() if c.human_until and c.mode is Mode.HUMAN else None,
                    "last_user_at": c.last_user_at.isoformat() if c.last_user_at else None,
                }
            )
        return out

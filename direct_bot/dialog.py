"""Логика диалога без сети: что ответить на сообщение и что сделать дальше.

Функции меняют `Conversation` и возвращают `Decision`. Отправкой сообщений,
заявками и уведомлениями занимается `service.DirectBot`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from direct_bot.extract import clean_name, find_name, find_phone, format_phone
from direct_bot.models import Conversation, Lead, LeadStep, Mode, OutMessage
from direct_bot.scenarios import Intent, Scenarios, normalize

CANCEL_WORDS = ("скасува", "отмен", "не треба", "не надо", "передумал", "стоп")


@dataclass
class Decision:
    messages: list[OutMessage] = field(default_factory=list)
    lead: Lead | None = None
    handover: str | None = None  # причина, если диалог передан человеку
    intent: str | None = None  # распознанный сценарий, для логов и статистики


def _qr(items) -> list[tuple[str, str]]:
    return [(q.title, q.payload) for q in items]


def handle_message(
    conv: Conversation,
    text: str,
    payload: str | None,
    now: datetime,
    sc: Scenarios,
    has_attachment: bool = False,
) -> Decision:
    is_new = conv.last_user_at is None
    conv.last_user_at = now

    if conv.mode is Mode.HUMAN:
        if conv.human_until and now < conv.human_until:
            return Decision()  # менеджер ведёт диалог, бот молчит
        conv.mode, conv.human_until = Mode.BOT, None

    if payload:
        return _handle_payload(conv, payload, now, sc)

    if sc.wants_human(text):
        return handover(conv, now, sc, "клієнт попросив менеджера")

    if conv.mode is Mode.LEAD:
        return _lead_step(conv, text, now, sc, has_attachment)

    if has_attachment and not text:
        return handover(conv, now, sc, "клієнт надіслав фото або файл")

    phone = find_phone(text)
    if phone:
        # «Мій номер 050..., передзвоніть» — сразу берём номер и оформляем заявку.
        conv.phone = phone
        conv.name = conv.name or find_name(text)
        return start_lead(conv, now, sc)

    intent = sc.match(text)
    if intent:
        return _answer(conv, intent, now, sc)

    if is_new:
        return Decision([OutMessage(sc.texts["greeting"], _qr(sc.menu))], intent="greeting")

    conv.misses += 1
    if conv.misses >= sc.max_misses:
        conv.misses = 0
        return Decision(
            [OutMessage(sc.texts["offer_manager"], [("🙋 Так, менеджера", "MANAGER"), ("📋 Меню", "MENU")])],
            intent="unknown",
        )
    return Decision([OutMessage(sc.texts["fallback"], _qr(sc.menu))], intent="unknown")


def _handle_payload(conv: Conversation, payload: str, now: datetime, sc: Scenarios) -> Decision:
    if payload == "LEAD":
        return start_lead(conv, now, sc)
    if payload == "MANAGER":
        return handover(conv, now, sc, "клієнт натиснув «Менеджер»")
    if payload.startswith("INTENT:"):
        intent = sc.intent(payload.removeprefix("INTENT:"))
        if intent:
            return _answer(conv, intent, now, sc)
    conv.mode, conv.lead_step = Mode.BOT, None
    return Decision([OutMessage(sc.texts["greeting"], _qr(sc.menu))], intent="menu")


def _answer(conv: Conversation, intent: Intent, now: datetime, sc: Scenarios) -> Decision:
    conv.misses = 0
    if intent.action == "lead":
        return start_lead(conv, now, sc)
    if intent.id != "greeting" and intent.id not in conv.interests:
        conv.interests.append(intent.id)
    text = sc.render(intent.answer, now)
    return Decision([OutMessage(text, _qr(intent.quick_replies))], intent=intent.id)


# ---------- заявка ----------


def _next_step(conv: Conversation) -> LeadStep | None:
    if not conv.name:
        return LeadStep.NAME
    if not conv.phone:
        return LeadStep.PHONE
    if not conv.want:
        return LeadStep.WANT
    return None


def _ask(conv: Conversation, sc: Scenarios) -> OutMessage:
    step = conv.lead_step
    if step is LeadStep.NAME:
        return OutMessage(sc.texts["lead_ask_name"], [("❌ Скасувати", "MENU")])
    if step is LeadStep.PHONE:
        return OutMessage(sc.texts["lead_ask_phone"].format(name=conv.name))
    return OutMessage(sc.texts["lead_ask_want"])


def start_lead(conv: Conversation, now: datetime, sc: Scenarios) -> Decision:
    conv.mode = Mode.LEAD
    conv.want = None  # каждый заказ спрашиваем заново, имя и телефон помним
    conv.phone_tries = 0
    conv.followup_sent = False
    conv.lead_step = _next_step(conv)
    return Decision([_ask(conv, sc)], intent="lead")


def _lead_step(conv: Conversation, text: str, now: datetime, sc: Scenarios, has_attachment: bool) -> Decision:
    norm = normalize(text)
    if any(w in norm for w in CANCEL_WORDS):
        conv.mode, conv.lead_step = Mode.BOT, None
        return Decision([OutMessage(sc.texts["lead_cancelled"], _qr(sc.menu))], intent="lead_cancel")

    phone = find_phone(text)
    if phone:
        conv.phone = phone
    step = conv.lead_step

    if step is LeadStep.NAME:
        name = clean_name(text) if not phone else find_name(text)
        if name:
            conv.name = name
    elif step is LeadStep.PHONE and not phone:
        intent = sc.match(text)
        if intent and intent.id != "greeting" and not intent.action:
            # Клиент отвлёкся на вопрос: отвечаем и снова просим номер.
            answer = _answer(conv, intent, now, sc).messages[0]
            return Decision([OutMessage(answer.text), _ask(conv, sc)], intent=intent.id)
        conv.phone_tries += 1
        if conv.phone_tries >= 3:
            return handover(conv, now, sc, "не вдалося отримати номер телефону")
        return Decision([OutMessage(sc.texts["lead_bad_phone"])], intent="lead")
    elif step is LeadStep.WANT:
        if text.strip() and len(text.strip()) >= 2:
            conv.want = text.strip()
        elif has_attachment:
            conv.want = "фото товару в Direct"

    if step is LeadStep.NAME and not conv.name:
        intent = sc.match(text)
        if intent and intent.id != "greeting" and not intent.action:
            answer = _answer(conv, intent, now, sc).messages[0]
            return Decision([OutMessage(answer.text), _ask(conv, sc)], intent=intent.id)
        return Decision([OutMessage("Напишіть, будь ласка, ваше ім'я 🙂")], intent="lead")

    conv.lead_step = _next_step(conv)
    if conv.lead_step is not None:
        return Decision([_ask(conv, sc)], intent="lead")
    return _complete_lead(conv, now, sc)


def _complete_lead(conv: Conversation, now: datetime, sc: Scenarios) -> Decision:
    lead = Lead(
        igsid=conv.igsid,
        name=conv.name,
        phone=conv.phone,
        want=conv.want,
        username=conv.username,
        interests=list(conv.interests),
        created_at=now,
    )
    conv.mode, conv.lead_step = Mode.BOT, None
    text = sc.texts["lead_done"].format(name=conv.name, phone=format_phone(conv.phone), when=sc.describe_next_open(now))
    return Decision([OutMessage(text)], lead=lead, intent="lead_done")


# ---------- менеджер ----------


def handover(conv: Conversation, now: datetime, sc: Scenarios, reason: str) -> Decision:
    conv.mode = Mode.HUMAN
    conv.human_until = now + sc.human_pause
    text = sc.texts["handover"]
    if not sc.is_open(now):
        text += " " + sc.texts["handover_offhours"].format(next_open=sc.describe_next_open(now))
    return Decision([OutMessage(text)], handover=reason, intent="handover")


def human_replied(conv: Conversation, now: datetime, sc: Scenarios) -> None:
    """Менеджер ответил сам из приложения Instagram: бот замолкает на паузу."""
    conv.mode = Mode.HUMAN
    conv.human_until = now + sc.human_pause


def release(conv: Conversation) -> None:
    """Менеджер вернул диалог боту."""
    conv.mode, conv.human_until, conv.lead_step, conv.misses = Mode.BOT, None, None, 0


# ---------- напоминания ----------


def followup(conv: Conversation, now: datetime, sc: Scenarios) -> str | None:
    """Что делать с незаконченной заявкой: 'send', 'window_closed' или None (ничего).

    Instagram разрешает писать клиенту только 24 часа после его последнего
    сообщения, поэтому напоминание за пределами окна не отправляется.
    """
    if conv.mode is not Mode.LEAD or conv.followup_sent or conv.last_user_at is None:
        return None
    if now - conv.last_user_at < sc.followup_after:
        return None
    conv.followup_sent = True
    return "send" if conv.window_open(now) else "window_closed"

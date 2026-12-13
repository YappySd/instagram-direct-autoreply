from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class Mode(StrEnum):
    BOT = "bot"  # бот отвечает на вопросы
    LEAD = "lead"  # бот собирает заявку по шагам
    HUMAN = "human"  # диалог у менеджера, бот молчит


class LeadStep(StrEnum):
    NAME = "name"
    PHONE = "phone"
    WANT = "want"


@dataclass
class Conversation:
    igsid: str  # Instagram-scoped ID клиента
    mode: Mode = Mode.BOT
    lead_step: LeadStep | None = None
    name: str | None = None
    phone: str | None = None
    want: str | None = None
    username: str | None = None
    misses: int = 0
    phone_tries: int = 0
    interests: list[str] = field(default_factory=list)  # о чём спрашивал: price, delivery...
    human_until: datetime | None = None
    last_user_at: datetime | None = None
    last_bot_at: datetime | None = None
    followup_sent: bool = False

    def window_open(self, now: datetime, hours: float = 24) -> bool:
        """Можно ли писать клиенту: прошло меньше `hours` с его последнего сообщения."""
        return self.last_user_at is not None and (now - self.last_user_at).total_seconds() < hours * 3600


@dataclass
class Lead:
    igsid: str
    name: str
    phone: str
    want: str
    username: str | None
    interests: list[str]
    created_at: datetime
    id: int | None = None


@dataclass
class OutMessage:
    text: str
    quick_replies: list[tuple[str, str]] = field(default_factory=list)  # (title, payload)

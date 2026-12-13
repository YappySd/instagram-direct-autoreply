"""Сценарии из TOML: тексты, кнопки, часы работы и распознавание вопросов."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_NAMES_UK = ["понеділок", "вівторок", "середу", "четвер", "п'ятницю", "суботу", "неділю"]


@dataclass(frozen=True)
class QuickReply:
    title: str
    payload: str


@dataclass(frozen=True)
class Intent:
    id: str
    keywords: tuple[str, ...]
    answer: str
    quick_replies: tuple[QuickReply, ...]
    weight: float = 1.0
    action: str | None = None  # "lead" — начать оформление заявки


@dataclass
class Scenarios:
    business_name: str
    tz: ZoneInfo
    hours: dict[str, tuple[time, time] | None]
    human_pause: timedelta
    followup_after: timedelta
    texts: dict[str, str]
    menu: tuple[QuickReply, ...]
    handover_keywords: tuple[str, ...]
    max_misses: int
    intents: list[Intent] = field(default_factory=list)

    # ---------- распознавание ----------

    def match(self, text: str) -> Intent | None:
        """Самый подходящий сценарий для текста или None.

        Очки сценария — сумма совпавших ключевых слов (фраза из нескольких слов
        весит больше). Так «скільки коштує доставка» уходит в доставку:
        у неё совпала фраза, а у цены только основа.
        """
        norm = normalize(text)
        tokens = norm.split()
        best: tuple[float, Intent] | None = None
        for intent in self.intents:
            score = sum(_keyword_score(kw, norm, tokens) for kw in intent.keywords)
            score *= intent.weight
            if score and (best is None or score > best[0]):
                best = (score, intent)
        return best[1] if best else None

    def wants_human(self, text: str) -> bool:
        norm = normalize(text)
        return any(_keyword_score(kw, norm, norm.split()) for kw in self.handover_keywords)

    def intent(self, intent_id: str) -> Intent | None:
        return next((i for i in self.intents if i.id == intent_id), None)

    # ---------- часы работы ----------

    def is_open(self, now: datetime) -> bool:
        local = now.astimezone(self.tz)
        span = self.hours.get(DAYS[local.weekday()])
        return bool(span) and span[0] <= local.time() < span[1]

    def next_open(self, now: datetime) -> datetime | None:
        """Ближайший момент, когда менеджеры на месте (now, если уже открыто)."""
        local = now.astimezone(self.tz)
        if self.is_open(now):
            return local
        for add in range(0, 8):
            day = local.date() + timedelta(days=add)
            span = self.hours.get(DAYS[day.weekday()])
            if not span:
                continue
            start = datetime.combine(day, span[0], self.tz)
            if start > local:
                return start
        return None

    def describe_next_open(self, now: datetime) -> str:
        """«сьогодні до 19:00», «завтра з 09:00», «у понеділок з 09:00»."""
        local = now.astimezone(self.tz)
        if self.is_open(now):
            span = self.hours[DAYS[local.weekday()]]
            return f"найближчим часом (сьогодні працюємо до {span[1]:%H:%M})"
        nxt = self.next_open(now)
        if nxt is None:
            return "найближчим робочим днем"
        delta_days = (nxt.date() - local.date()).days
        if delta_days == 0:
            when = "сьогодні"
        elif delta_days == 1:
            when = "завтра"
        else:
            when = f"у {DAY_NAMES_UK[nxt.weekday()]}"
        return f"{when} з {nxt:%H:%M}"

    def hours_status(self, now: datetime) -> str:
        local = now.astimezone(self.tz)
        if self.is_open(now):
            span = self.hours[DAYS[local.weekday()]]
            return f"Так, зараз працюємо до {span[1]:%H:%M}."
        return f"Зараз зачинено, менеджери будуть {self.describe_next_open(now)}."

    # ---------- тексты ----------

    def render(self, template: str, now: datetime, **values: str) -> str:
        return template.format(
            greeting=self.texts["greeting"],
            hours_status=self.hours_status(now),
            business=self.business_name,
            **values,
        )


_PUNCT = re.compile(r"[^\w\s'’+]+", re.UNICODE)


def normalize(text: str) -> str:
    text = text.lower().replace("ё", "е").replace("’", "'").replace("ʼ", "'")
    text = _PUNCT.sub(" ", text)
    return " ".join(text.split())


def _keyword_score(keyword: str, norm: str, tokens: list[str]) -> float:
    keyword = normalize(keyword)
    if " " in keyword:
        return 1.5 if f" {keyword}" in f" {norm}" else 0.0
    return 1.0 if any(t.startswith(keyword) for t in tokens) else 0.0


def _parse_span(value: str) -> tuple[time, time] | None:
    if not value:
        return None
    start, end = value.split("-")
    return time.fromisoformat(start.strip()), time.fromisoformat(end.strip())


def _quick_replies(raw, menu: tuple[QuickReply, ...]) -> tuple[QuickReply, ...]:
    if raw == "menu":
        return menu
    return tuple(QuickReply(**qr) for qr in raw or [])


def load_scenarios(path: str | Path) -> Scenarios:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    biz = data["business"]
    menu = tuple(QuickReply(**qr) for qr in data.get("menu", []))
    if len(menu) > 13:
        raise ValueError("Instagram показывает не больше 13 быстрых ответов")
    intents = [
        Intent(
            id=raw["id"],
            keywords=tuple(raw["keywords"]),
            answer=raw["answer"],
            quick_replies=_quick_replies(raw.get("quick_replies"), menu),
            weight=float(raw.get("weight", 1.0)),
            action=raw.get("action"),
        )
        for raw in data.get("intents", [])
    ]
    return Scenarios(
        business_name=biz["name"],
        tz=ZoneInfo(biz.get("timezone", "Europe/Kyiv")),
        hours={day: _parse_span(biz["hours"].get(day, "")) for day in DAYS},
        human_pause=timedelta(hours=float(biz.get("human_pause_hours", 12))),
        followup_after=timedelta(hours=float(biz.get("followup_after_hours", 2))),
        texts=data["texts"],
        menu=menu,
        handover_keywords=tuple(data["handover"]["keywords"]),
        max_misses=int(data["handover"].get("max_misses", 2)),
        intents=intents,
    )

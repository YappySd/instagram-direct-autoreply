"""Достаём контакты из свободного текста переписки."""

from __future__ import annotations

import re

_PHONE = re.compile(r"(?:\+?\s*3\s*8)?[\s\-(]*0\s*\d{2}[\s\-)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}")
_NAME_INTRO = re.compile(
    r"(?:мене звати|мене звуть|меня зовут|я\s*[-—]|це|это)\s+([A-ZА-ЯІЇЄҐ][a-zа-яіїєґ'’]{1,20})",
    re.IGNORECASE,
)
_NAME_ONLY = re.compile(r"^[A-Za-zА-Яа-яІіЇїЄєҐґ'’\-]{2,20}(?:\s+[A-Za-zА-Яа-яІіЇїЄєҐґ'’\-]{2,20})?$")


def find_phone(text: str) -> str | None:
    """Первый украинский мобильный номер в тексте в формате +380XXXXXXXXX."""
    for match in _PHONE.finditer(text):
        phone = normalize_phone(match.group())
        if phone:
            return phone
    return None


def normalize_phone(raw: str) -> str | None:
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("380") and len(digits) == 12:
        return "+" + digits
    if digits.startswith("80") and len(digits) == 11:
        return "+3" + digits
    if digits.startswith("0") and len(digits) == 10:
        return "+38" + digits
    return None


def find_name(text: str) -> str | None:
    """Имя из фразы «мене звати Олена» / «меня зовут Андрей»."""
    match = _NAME_INTRO.search(text)
    return match.group(1).capitalize() if match else None


def clean_name(text: str) -> str | None:
    """Ответ на вопрос «как к вам обращаться?»: одно-два слова без цифр."""
    candidate = find_name(text) or text.strip().strip(".!,")
    if not _NAME_ONLY.match(candidate):
        return None
    return " ".join(part[:1].upper() + part[1:] for part in candidate.split())


def format_phone(phone: str) -> str:
    """+380671234567 → +38 067 123 45 67."""
    d = phone.lstrip("+")
    return f"+{d[:2]} {d[2:5]} {d[5:8]} {d[8:10]} {d[10:12]}"

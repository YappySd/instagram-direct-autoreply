"""Куда ещё складывать заявки: Google Таблица или CSV."""

from __future__ import annotations

import asyncio
import csv
from pathlib import Path
from typing import Protocol

from direct_bot.extract import format_phone
from direct_bot.models import Lead
from direct_bot.telegram import INTEREST_NAMES

HEADER = ["№", "Дата", "Ім'я", "Телефон", "Що хоче", "Instagram", "Питав про", "Статус"]


def lead_row(lead: Lead, tz) -> list[str]:
    return [
        str(lead.id or ""),
        lead.created_at.astimezone(tz).strftime("%d.%m.%Y %H:%M"),
        lead.name,
        format_phone(lead.phone),
        lead.want,
        f"@{lead.username}" if lead.username else lead.igsid,
        ", ".join(INTEREST_NAMES.get(i, i) for i in lead.interests),
        "нова",
    ]


class LeadSink(Protocol):
    async def append(self, lead: Lead) -> None: ...


class GoogleSheetSink:
    """Добавляет строку в Google Таблицу через сервисный аккаунт (gspread).

    Таблицу нужно расшарить на email сервисного аккаунта с правом редактирования.
    """

    def __init__(self, spreadsheet_id: str, credentials_file: str, tz, worksheet: str = "Заявки"):
        import gspread  # импорт здесь, чтобы демо и тесты работали без Google

        client = gspread.service_account(filename=credentials_file)
        book = client.open_by_key(spreadsheet_id)
        try:
            self._ws = book.worksheet(worksheet)
        except gspread.WorksheetNotFound:
            self._ws = book.add_worksheet(worksheet, rows=1000, cols=len(HEADER))
            self._ws.append_row(HEADER)
        self._tz = tz

    async def append(self, lead: Lead) -> None:
        await asyncio.to_thread(self._ws.append_row, lead_row(lead, self._tz), value_input_option="USER_ENTERED")


class CsvSink:
    """Локальный файл: для демо или как резервная копия рядом с таблицей."""

    def __init__(self, path: str, tz):
        self._path = Path(path)
        self._tz = tz

    async def append(self, lead: Lead) -> None:
        await asyncio.to_thread(self._write, lead_row(lead, self._tz))

    def _write(self, row: list[str]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        new = not self._path.exists()
        with self._path.open("a", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            if new:
                writer.writerow(HEADER)
            writer.writerow(row)

"""SQLite: состояние диалогов, история сообщений, заявки, защита от повторных вебхуков."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from direct_bot.models import Conversation, Lead, LeadStep, Mode

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    igsid TEXT PRIMARY KEY,
    data  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    igsid     TEXT NOT NULL,
    direction TEXT NOT NULL,          -- in | bot | human
    text      TEXT NOT NULL,
    mid       TEXT,
    at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_igsid ON messages(igsid, id);
CREATE INDEX IF NOT EXISTS messages_mid ON messages(mid);
CREATE TABLE IF NOT EXISTS processed (
    mid TEXT PRIMARY KEY,
    at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS leads (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    igsid      TEXT NOT NULL,
    data       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    telegram   INTEGER NOT NULL DEFAULT 0,
    sheet      INTEGER NOT NULL DEFAULT 0
);
"""


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class Storage:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(_SCHEMA)
        self._lock = threading.Lock()

    # ---------- дедупликация ----------

    def first_time(self, mid: str, now: datetime) -> bool:
        """True, если событие с этим mid пришло впервые (Meta повторяет доставку до 36 часов)."""
        with self._lock:
            cur = self._db.execute("INSERT OR IGNORE INTO processed (mid, at) VALUES (?, ?)", (mid, now.isoformat()))
            self._db.commit()
            return cur.rowcount == 1

    # ---------- диалоги ----------

    def get(self, igsid: str) -> Conversation:
        with self._lock:
            row = self._db.execute("SELECT data FROM conversations WHERE igsid = ?", (igsid,)).fetchone()
        if not row:
            return Conversation(igsid=igsid)
        raw = json.loads(row[0])
        return Conversation(
            igsid=igsid,
            mode=Mode(raw["mode"]),
            lead_step=LeadStep(raw["lead_step"]) if raw.get("lead_step") else None,
            name=raw.get("name"),
            phone=raw.get("phone"),
            want=raw.get("want"),
            username=raw.get("username"),
            misses=raw.get("misses", 0),
            phone_tries=raw.get("phone_tries", 0),
            interests=raw.get("interests", []),
            human_until=_dt(raw.get("human_until")),
            last_user_at=_dt(raw.get("last_user_at")),
            last_bot_at=_dt(raw.get("last_bot_at")),
            followup_sent=raw.get("followup_sent", False),
        )

    def save(self, conv: Conversation) -> None:
        raw = {
            "mode": conv.mode.value,
            "lead_step": conv.lead_step.value if conv.lead_step else None,
            "name": conv.name,
            "phone": conv.phone,
            "want": conv.want,
            "username": conv.username,
            "misses": conv.misses,
            "phone_tries": conv.phone_tries,
            "interests": conv.interests,
            "human_until": conv.human_until.isoformat() if conv.human_until else None,
            "last_user_at": conv.last_user_at.isoformat() if conv.last_user_at else None,
            "last_bot_at": conv.last_bot_at.isoformat() if conv.last_bot_at else None,
            "followup_sent": conv.followup_sent,
        }
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO conversations (igsid, data) VALUES (?, ?)",
                (conv.igsid, json.dumps(raw, ensure_ascii=False)),
            )
            self._db.commit()

    def all_conversations(self) -> list[Conversation]:
        with self._lock:
            ids = [r[0] for r in self._db.execute("SELECT igsid FROM conversations")]
        return [self.get(i) for i in ids]

    # ---------- сообщения ----------

    def add_message(self, igsid: str, direction: str, text: str, mid: str | None, at: datetime) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO messages (igsid, direction, text, mid, at) VALUES (?, ?, ?, ?, ?)",
                (igsid, direction, text, mid, at.isoformat()),
            )
            self._db.commit()

    def sent_by_bot(self, mid: str) -> bool:
        """Отправил ли это сообщение сам бот (отличаем от ответа менеджера в echo)."""
        with self._lock:
            row = self._db.execute("SELECT 1 FROM messages WHERE mid = ? AND direction = 'bot'", (mid,)).fetchone()
        return row is not None

    def history(self, igsid: str, limit: int = 6) -> list[tuple[str, str]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT direction, text FROM messages WHERE igsid = ? ORDER BY id DESC LIMIT ?",
                (igsid, limit),
            ).fetchall()
        return list(reversed(rows))

    # ---------- заявки ----------

    def add_lead(self, lead: Lead) -> int:
        data = {
            "name": lead.name,
            "phone": lead.phone,
            "want": lead.want,
            "username": lead.username,
            "interests": lead.interests,
        }
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO leads (igsid, data, created_at) VALUES (?, ?, ?)",
                (lead.igsid, json.dumps(data, ensure_ascii=False), lead.created_at.isoformat()),
            )
            self._db.commit()
            return cur.lastrowid

    def mark_delivered(self, lead_id: int, channel: str) -> None:
        if channel not in ("telegram", "sheet"):
            raise ValueError(channel)
        with self._lock:
            self._db.execute(f"UPDATE leads SET {channel} = 1 WHERE id = ?", (lead_id,))
            self._db.commit()

    def leads(self, undelivered_only: bool = False) -> list[tuple[Lead, bool, bool]]:
        sql = "SELECT id, igsid, data, created_at, telegram, sheet FROM leads"
        if undelivered_only:
            sql += " WHERE telegram = 0 OR sheet = 0"
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY id").fetchall()
        out = []
        for lead_id, igsid, data, created, tg, sheet in rows:
            raw = json.loads(data)
            lead = Lead(
                id=lead_id,
                igsid=igsid,
                name=raw["name"],
                phone=raw["phone"],
                want=raw["want"],
                username=raw.get("username"),
                interests=raw.get("interests", []),
                created_at=datetime.fromisoformat(created),
            )
            out.append((lead, bool(tg), bool(sheet)))
        return out

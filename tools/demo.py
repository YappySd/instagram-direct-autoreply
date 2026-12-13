"""Демо-прогон без ключей: настоящий FastAPI-сервис, подписанные вебхуки, заглушки Meta и Telegram.

    python tools/demo.py

Печатает переписки, уведомления менеджеру и заявки, а также сохраняет:
    examples/demo-log.txt     — читаемый лог прогона
    examples/demo-run.json    — то же в JSON (из него рисуются картинки в docs/)
    examples/leads.csv        — строки, которые ушли бы в Google Таблицу
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import logging
import re
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from direct_bot.app import create_app  # noqa: E402
from direct_bot.config import Settings  # noqa: E402
from direct_bot.graph import InstagramClient  # noqa: E402
from direct_bot.mocks import FakeInstagram, FakeTelegram  # noqa: E402
from direct_bot.scenarios import load_scenarios  # noqa: E402
from direct_bot.service import DirectBot  # noqa: E402
from direct_bot.sinks import CsvSink  # noqa: E402
from direct_bot.storage import Storage  # noqa: E402

ACCOUNT = "17841400000000001"
SECRET = "demo-app-secret"
EXAMPLES = ROOT / "examples"

# Вымышленные клиенты. IGSID и ники придуманы.
PROFILES = {
    "1180000000000001": {"name": "Olena", "username": "olena.teplo_test"},
    "1180000000000002": {"name": "Andrii", "username": "andrii.lutsk_test"},
    "1180000000000003": {"name": "Iryna", "username": "iryna.home_test"},
    "1180000000000004": {"name": "Maksym", "username": "maks.kharkiv_test"},
    "1180000000000005": {"name": "Svitlana", "username": "svitlana.opt_test"},
}
OLENA, ANDRII, IRYNA, MAKS, SVITLANA = PROFILES


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class Demo:
    def __init__(self, workdir: Path):
        self.sc = load_scenarios(ROOT / "config" / "scenarios.toml")
        self.clock = Clock(datetime(2026, 12, 7, 16, 0, tzinfo=UTC))
        self.ig = FakeInstagram(PROFILES)
        self.tg = FakeTelegram()
        csv_path = EXAMPLES / "leads.csv"
        csv_path.unlink(missing_ok=True)
        self.bot = DirectBot(
            self.sc,
            Storage(str(workdir / "demo.sqlite3")),
            InstagramClient("demo-token", ACCOUNT, http=httpx.AsyncClient(transport=self.ig.transport())),
            _tg_client(self.tg),
            [CsvSink(str(csv_path), self.sc.tz)],
            clock=self.clock,
            account_id=ACCOUNT,
        )
        settings = Settings(
            demo_mode=True,
            meta_app_secret=SECRET,
            webhook_verify_token="demo-verify",
            telegram_webhook_secret="demo-tg-secret",
            admin_token="demo-admin",
        )
        self.client = TestClient(create_app(settings, self.bot, run_followups=False))
        self.dialogs: dict[str, list[dict]] = {k: [] for k in PROFILES}
        self.telegram: list[dict] = []
        self.log: list[str] = []
        self._n = 0

    # ---------- время ----------

    def at(self, day: int, hhmm: str) -> None:
        h, m = map(int, hhmm.split(":"))
        local = datetime(2026, 12, day, h, m, tzinfo=self.sc.tz)
        self.clock.now = local.astimezone(UTC)

    def tick(self, minutes: float = 1) -> None:
        self.clock.now += timedelta(minutes=minutes)

    def stamp(self) -> str:
        return self.clock().astimezone(self.sc.tz).strftime("%d.%m %H:%M")

    # ---------- события ----------

    def _post(self, event: dict, mid: str | None = None) -> int:
        body = json.dumps(
            {
                "object": "instagram",
                "entry": [{"id": ACCOUNT, "time": int(self.clock().timestamp() * 1000), "messaging": [event]}],
            },
            ensure_ascii=False,
        ).encode()
        sig = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        return self.client.post(
            "/webhook", content=body, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"}
        ).status_code

    def say(
        self, igsid: str, text: str = "", payload: str | None = None, photo: bool = False, mid: str | None = None
    ) -> None:
        self._n += 1
        mid = mid or f"m_in_{self._n}"
        message: dict = {"mid": mid}
        if text:
            message["text"] = text
        if payload:
            message["quick_reply"] = {"payload": payload}
        if photo:
            message["attachments"] = [{"type": "image", "payload": {"url": "https://example.com/photo.jpg"}}]
        shown = text or "📷 фото"
        self._record(igsid, "client", shown + ("  [кнопка]" if payload else ""), tapped=bool(payload))
        before_ig, before_tg = len(self.ig.sent), len(self.tg.calls)
        self._post(
            {
                "sender": {"id": igsid},
                "recipient": {"id": ACCOUNT},
                "timestamp": int(self.clock().timestamp() * 1000),
                "message": message,
            }
        )
        self._collect(before_ig, before_tg)
        self.tick(1)

    def manager_in_app(self, igsid: str, text: str) -> None:
        """Менеджер отвечает сам в приложении Instagram: Meta присылает echo."""
        self._n += 1
        self._record(igsid, "manager", text)
        self._post(
            {
                "sender": {"id": ACCOUNT},
                "recipient": {"id": igsid},
                "timestamp": int(self.clock().timestamp() * 1000),
                "message": {"mid": f"m_manager_{self._n}", "text": text, "is_echo": True},
            }
        )
        self.tick(1)

    def press_telegram(self, data: str) -> None:
        msg = next(
            m
            for m in reversed(self.tg.messages)
            if any(
                b["callback_data"] == data for row in m.get("reply_markup", {}).get("inline_keyboard", []) for b in row
            )
        )
        before = len(self.tg.calls)
        update = {
            "callback_query": {
                "id": f"cb{self._n}",
                "data": data,
                "message": {"message_id": 1, "chat": {"id": -100}, "text": msg["text"]},
            }
        }
        self.client.post(
            "/telegram/webhook", json=update, headers={"X-Telegram-Bot-Api-Secret-Token": "demo-tg-secret"}
        )
        for method, payload in self.tg.calls[before:]:
            if method == "editMessageText":
                note = payload["text"].rsplit("\n\n", 1)[-1]
                self.log.append(f"[{self.stamp()}] Telegram: менеджер нажал кнопку → {note}")
                self.telegram.append({"time": self.stamp(), "kind": "pressed", "text": note, "buttons": []})
        self.tick(1)

    def _collect(self, before_ig: int, before_tg: int) -> None:
        for sent in self.ig.sent[before_ig:]:
            igsid = sent["recipient"]["id"]
            buttons = [q["title"] for q in sent["message"].get("quick_replies", [])]
            who = "manager" if sent.get("tag") else "bot"
            self._record(igsid, who, sent["message"]["text"], buttons=buttons, tag=sent.get("tag"))
        for method, payload in self.tg.calls[before_tg:]:
            if method != "sendMessage":
                continue
            buttons = [b["text"] for row in payload.get("reply_markup", {}).get("inline_keyboard", []) for b in row]
            plain = html.unescape(re.sub(r"<[^>]+>", "", payload["text"]))
            self.telegram.append({"time": self.stamp(), "kind": "message", "text": plain, "buttons": buttons})
            self.log.append(
                f"[{self.stamp()}] ✈️ Telegram менеджерам:\n"
                + _indent(plain)
                + (f"\n      [{' | '.join(buttons)}]" if buttons else "")
            )

    def _record(self, igsid: str, who: str, text: str, buttons=None, tag=None, tapped=False) -> None:
        self.dialogs[igsid].append(
            {"time": self.stamp(), "who": who, "text": text, "buttons": buttons or [], "tag": tag, "tapped": tapped}
        )
        label = {
            "client": f"👤 @{PROFILES[igsid]['username']}",
            "bot": "🤖 бот",
            "manager": "🙋 менеджер" + (" (тег HUMAN_AGENT)" if tag else ""),
        }[who]
        line = f"[{self.stamp()}] {label}: {text}"
        if buttons:
            line += f"\n      [{' | '.join(buttons)}]"
        self.log.append(line)

    def section(self, title: str) -> None:
        self.log.append(f"\n=== {title} ===")


def _tg_client(fake: FakeTelegram):
    from direct_bot.telegram import TelegramNotifier

    return TelegramNotifier("demo", "-1001234567890", http=httpx.AsyncClient(transport=fake.transport()))


def _indent(text: str) -> str:
    return "\n".join("      " + line for line in text.splitlines())


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    EXAMPLES.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        d = Demo(Path(tmp))
        run(d)
        leads = [
            {
                "id": lead.id,
                "name": lead.name,
                "phone": lead.phone,
                "want": lead.want,
                "username": lead.username,
                "interests": lead.interests,
                "created": lead.created_at.astimezone(d.sc.tz).strftime("%d.%m.%Y %H:%M"),
                "telegram": tg_ok,
                "sheet": sheet_ok,
            }
            for lead, tg_ok, sheet_ok in d.bot.db.leads()
        ]
    names = {k: v["username"] for k, v in PROFILES.items()}
    out = {
        "business": d.sc.business_name,
        "usernames": names,
        "dialogs": d.dialogs,
        "telegram": d.telegram,
        "leads": leads,
    }
    (EXAMPLES / "demo-run.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    text = "\n".join(d.log).strip() + "\n"
    (EXAMPLES / "demo-log.txt").write_text(text, encoding="utf-8")
    print(text)
    print(
        f"Заявок: {len(leads)}, сообщений бота: {sum(1 for m in d.ig.sent if not m.get('tag'))}, "
        f"уведомлений в Telegram: {len(d.tg.messages)}"
    )


def run(d: Demo) -> None:
    # Понедельник вечером Светлана просит менеджера (опт), менеджер отвечает только в среду.
    d.section("Пн 7.12, 18:00. Светлана просит менеджера (опт)")
    d.at(7, "18:00")
    d.say(SVITLANA, "Добрий вечір! Покличте менеджера, хочу оптом 20 пледів")

    d.section("Ср 9.12, 11:40. Олена: цена → заказ по кнопкам")
    d.at(9, "11:40")
    d.say(OLENA, "Привіт! Скільки коштує плед?")
    d.say(OLENA, "🛒 Замовити", payload="LEAD")
    d.say(OLENA, "Олена")
    d.say(OLENA, "067 123 45 67")
    d.say(OLENA, "Плед 150х200 графітовий, 1 шт")

    d.section("Meta повторила последний вебхук Олены: дубль пропущен, второго ответа нет")
    before = len(d.ig.sent)
    d._post(
        {
            "sender": {"id": OLENA},
            "recipient": {"id": ACCOUNT},
            "timestamp": 0,
            "message": {"mid": f"m_in_{d._n}", "text": "Плед 150х200 графітовий, 1 шт"},
        }
    )
    d.log.append(f"[{d.stamp()}] повтор m_in_{d._n}: новых ответов {len(d.ig.sent) - before}")

    d.section("Ср 9.12, 12:05. Андрей: доставка, наличие, фото → менеджер → бот снова отвечает")
    d.at(9, "12:05")
    d.say(ANDRII, "Доставка в Луцьк скільки йде?")
    d.say(ANDRII, "а сірий плед 200х220 є в наявності?")
    d.say(ANDRII, photo=True)
    d.tick(6)
    d.manager_in_app(ANDRII, "Добрий день! Сірий 200х220 є, 1 290 грн. Відправити сьогодні?")
    d.say(ANDRII, "Так, відправляйте")
    d.tick(10)
    d.manager_in_app(ANDRII, "Готово, ТТН надішлю ввечері 🙌")
    d.press_telegram(f"release:{ANDRII}")
    d.say(ANDRII, "Дякую! А оплата при отриманні можлива?")

    d.section("Ср 9.12, 12:30. Менеджер отвечает Светлане через API: прошло 42 часа, нужен тег HUMAN_AGENT")
    d.at(9, "12:30")
    before = len(d.ig.sent)
    resp = d.client.post(
        f"/admin/conversations/{SVITLANA}/reply",
        json={"text": "Світлано, добрий день! Для опту від 20 шт знижка 15%, надішлю прайс."},
        headers={"X-Admin-Token": "demo-admin"},
    )
    d._collect(before, len(d.tg.calls))
    d.log.append(f"      ответ API: {resp.json()}")

    d.section("Ср 9.12, 14:10. Максим начал заказ и замолчал")
    d.at(9, "14:10")
    d.say(MAKS, "Хочу замовити дві подушки")
    d.say(MAKS, "Максим")

    d.section("Ср 9.12, 16:15. Плановое напоминание о незаконченной заявке")
    d.at(9, "16:15")
    before = len(d.ig.sent)
    stats = d.client.post("/admin/followups", headers={"X-Admin-Token": "demo-admin"}).json()
    d._collect(before, len(d.tg.calls))
    d.log.append(f"      итог: {stats}")
    d.at(9, "16:20")
    d.say(MAKS, "✅ Продовжити", payload="LEAD")
    d.say(MAKS, "+38 (063) 000-11-22")
    d.say(MAKS, "Подушки 50х70, 2 шт")

    d.section("Ср 9.12, 21:30. Ирина пишет вечером, номер в свободном тексте")
    d.at(9, "21:30")
    d.say(IRYNA, "Добрий вечір, ви зараз працюєте?")
    d.say(IRYNA, "Мене звати Ірина, мій номер 050 111 22 33, передзвоніть завтра")
    d.say(IRYNA, "Комплект постільної білизни євро, бежевий")

    d.section("Запрос с поддельной подписью")
    body = b'{"object":"instagram","entry":[]}'
    code = d.client.post("/webhook", content=body, headers={"X-Hub-Signature-256": "sha256=deadbeef"}).status_code
    d.log.append(f"      POST /webhook без верной подписи → HTTP {code}")


if __name__ == "__main__":
    main()

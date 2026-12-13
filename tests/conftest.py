import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from direct_bot.app import create_app
from direct_bot.config import Settings
from direct_bot.graph import InstagramClient
from direct_bot.mocks import FakeInstagram, FakeTelegram
from direct_bot.scenarios import load_scenarios
from direct_bot.service import DirectBot
from direct_bot.sinks import CsvSink
from direct_bot.storage import Storage
from direct_bot.telegram import TelegramNotifier

ROOT = Path(__file__).resolve().parent.parent
SECRET = "test-app-secret"
ACCOUNT = "17841400000000001"
# среда 10 декабря 2025, 12:00 по Киеву: магазин открыт
OPEN_TIME = datetime(2025, 12, 10, 10, 0, tzinfo=UTC)


@pytest.fixture
def sc():
    return load_scenarios(ROOT / "config" / "scenarios.toml")


class Clock:
    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


@pytest.fixture
def clock():
    return Clock(OPEN_TIME)


@pytest.fixture
def env(tmp_path, sc, clock):
    ig = FakeInstagram(profiles={"igsid_olena": {"name": "Olena", "username": "olena.home"}})
    tg = FakeTelegram()
    bot = DirectBot(
        sc,
        Storage(str(tmp_path / "db.sqlite3")),
        InstagramClient("token", ACCOUNT, http=httpx.AsyncClient(transport=ig.transport())),
        TelegramNotifier("t", "-100", http=httpx.AsyncClient(transport=tg.transport())),
        [CsvSink(str(tmp_path / "leads.csv"), sc.tz)],
        clock=clock,
        account_id=ACCOUNT,
    )
    settings = Settings(
        demo_mode=True,
        meta_app_secret=SECRET,
        webhook_verify_token="verify-me",
        telegram_webhook_secret="tg-secret",
        admin_token="admin",
    )
    client = TestClient(create_app(settings, bot, run_followups=False))

    class Env:
        pass

    e = Env()
    e.ig, e.tg, e.bot, e.client, e.clock, e.csv = ig, tg, bot, client, clock, tmp_path / "leads.csv"
    e.counter = 0

    def say(igsid, text=None, payload=None, attachment=False, mid=None):
        e.counter += 1
        message = {"mid": mid or f"m_in_{e.counter}"}
        if text is not None:
            message["text"] = text
        if payload:
            message["quick_reply"] = {"payload": payload}
        if attachment:
            message["attachments"] = [{"type": "image", "payload": {"url": "https://example.com/p.jpg"}}]
        return post(
            e,
            {
                "sender": {"id": igsid},
                "recipient": {"id": ACCOUNT},
                "timestamp": int(clock().timestamp() * 1000),
                "message": message,
            },
        )

    def echo(igsid, text, mid):
        return post(
            e,
            {
                "sender": {"id": ACCOUNT},
                "recipient": {"id": igsid},
                "timestamp": int(clock().timestamp() * 1000),
                "message": {"mid": mid, "text": text, "is_echo": True},
            },
        )

    e.say, e.echo = say, echo
    return e


def signed(body: bytes) -> dict:
    sig = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return {"X-Hub-Signature-256": f"sha256={sig}", "Content-Type": "application/json"}


def post(e, event: dict):
    body = json.dumps(
        {
            "object": "instagram",
            "entry": [{"id": ACCOUNT, "time": int(e.clock().timestamp() * 1000), "messaging": [event]}],
        }
    ).encode()
    resp = e.client.post("/webhook", content=body, headers=signed(body))
    assert resp.status_code == 200, resp.text
    return resp

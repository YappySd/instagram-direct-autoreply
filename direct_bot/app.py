"""FastAPI-приложение: вебхук Instagram, кнопки Telegram и служебное API."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from direct_bot.config import Settings
from direct_bot.graph import InstagramClient
from direct_bot.scenarios import load_scenarios
from direct_bot.service import DirectBot
from direct_bot.sinks import CsvSink, GoogleSheetSink
from direct_bot.storage import Storage
from direct_bot.telegram import TelegramNotifier

log = logging.getLogger(__name__)


def verify_signature(body: bytes, header: str | None, app_secret: str) -> bool:
    """X-Hub-Signature-256: sha256=<HMAC-SHA256 сырого тела ключом App Secret>."""
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def build_bot(settings: Settings) -> DirectBot:
    """Собирает сервис из настроек. В демо-режиме вместо Meta и Telegram работают заглушки."""
    sc = load_scenarios(settings.scenarios_file)
    storage = Storage(settings.db_path)
    if settings.demo_mode:
        from direct_bot.mocks import FakeInstagram, FakeTelegram

        ig_http = httpx.AsyncClient(transport=FakeInstagram().transport())
        tg_http = httpx.AsyncClient(transport=FakeTelegram().transport())
        token, chat = "demo", "demo"
    else:
        ig_http = tg_http = None
        token, chat = settings.telegram_bot_token, settings.telegram_chat_id
    instagram = InstagramClient(
        settings.ig_access_token or "demo", settings.ig_account_id, settings.graph_api_version, http=ig_http
    )
    telegram = TelegramNotifier(token, chat, http=tg_http) if token and chat else None
    sinks = []
    if settings.google_sheet_id and settings.google_credentials_file:
        sinks.append(GoogleSheetSink(settings.google_sheet_id, settings.google_credentials_file, sc.tz))
    if settings.leads_csv or settings.demo_mode:
        sinks.append(CsvSink(settings.leads_csv or "data/leads.csv", sc.tz))
    return DirectBot(
        sc,
        storage,
        instagram,
        telegram,
        sinks,
        account_id=settings.ig_account_id if settings.ig_account_id != "me" else None,
    )


class ReplyIn(BaseModel):
    text: str


def create_app(settings: Settings | None = None, bot: DirectBot | None = None, run_followups: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()
    bot = bot or build_bot(settings)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        task = None
        if run_followups and settings.followup_interval_sec > 0:
            task = asyncio.create_task(_followup_loop(bot, settings.followup_interval_sec))
        yield
        if task:
            task.cancel()

    app = FastAPI(title="Instagram Direct autoreply", lifespan=lifespan)
    app.state.bot = bot

    def check_admin(token: str | None) -> None:
        if not settings.admin_token or not hmac.compare_digest(token or "", settings.admin_token):
            raise HTTPException(401, "нужен заголовок X-Admin-Token")

    @app.get("/health")
    async def health():
        return {"ok": True}

    @app.get("/webhook", response_class=PlainTextResponse)
    async def verify(
        mode: str = Query("", alias="hub.mode"),
        token: str = Query("", alias="hub.verify_token"),
        challenge: str = Query("", alias="hub.challenge"),
    ):
        """Проверка адреса при подключении вебхука в кабинете Meta."""
        if (
            mode == "subscribe"
            and settings.webhook_verify_token
            and hmac.compare_digest(token, settings.webhook_verify_token)
        ):
            return challenge
        raise HTTPException(403, "verify token mismatch")

    @app.post("/webhook")
    async def webhook(request: Request, background: BackgroundTasks, x_hub_signature_256: str | None = Header(None)):
        body = await request.body()
        if not verify_signature(body, x_hub_signature_256, settings.meta_app_secret or "demo-secret"):
            raise HTTPException(403, "bad signature")
        try:
            payload = json.loads(body)
        except ValueError:
            raise HTTPException(400, "invalid json") from None
        # Meta ждёт быстрый 200, иначе повторит доставку. Обработка идёт в фоне.
        background.add_task(bot.handle_payload, payload)
        return {"ok": True}

    @app.post("/telegram/webhook")
    async def telegram_webhook(request: Request, x_telegram_bot_api_secret_token: str | None = Header(None)):
        """Кнопки под уведомлениями: «Беру діалог» и «Повернути бота»."""
        if not settings.telegram_webhook_secret or not hmac.compare_digest(
            x_telegram_bot_api_secret_token or "", settings.telegram_webhook_secret
        ):
            raise HTTPException(403, "bad secret")
        update = await request.json()
        cb = update.get("callback_query")
        if not cb or not bot.tg:
            return {"ok": True}
        action, _, igsid = (cb.get("data") or "").partition(":")
        if action == "release":
            bot.release(igsid)
            note, toast = "✅ Бот знову відповідає клієнту", "Бота повернуто"
        elif action == "take":
            bot.take(igsid)
            note, toast = "🙋 Діалог веде менеджер, бот мовчить", "Діалог ваш"
        else:
            return {"ok": True}
        await bot.tg.answer_callback(cb["id"], toast)
        msg = cb.get("message") or {}
        if msg.get("message_id"):
            await bot.tg.mark_done(msg["chat"]["id"], msg["message_id"], msg.get("text", ""), note)
        return {"ok": True}

    @app.get("/admin/conversations")
    async def conversations(x_admin_token: str | None = Header(None)):
        check_admin(x_admin_token)
        return bot.conversations()

    @app.post("/admin/conversations/{igsid}/release")
    async def release(igsid: str, x_admin_token: str | None = Header(None)):
        check_admin(x_admin_token)
        return {"mode": bot.release(igsid).mode.value}

    @app.post("/admin/conversations/{igsid}/reply")
    async def reply(igsid: str, data: ReplyIn, x_admin_token: str | None = Header(None)):
        check_admin(x_admin_token)
        try:
            kind = await bot.operator_reply(igsid, data.text)
        except PermissionError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"sent": True, "window": kind}

    @app.post("/admin/followups")
    async def followups(x_admin_token: str | None = Header(None)):
        check_admin(x_admin_token)
        return await bot.run_followups()

    return app


async def _followup_loop(bot: DirectBot, interval: int) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await bot.run_followups()
        except Exception:
            log.exception("Ошибка при отправке напоминаний")


def app_factory() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return create_app()

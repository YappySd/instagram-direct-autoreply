import csv
import json

from tests.conftest import ACCOUNT


def test_verify_endpoint(env):
    ok = env.client.get(
        "/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "1158201444"}
    )
    assert ok.status_code == 200 and ok.text == "1158201444"
    bad = env.client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "1"})
    assert bad.status_code == 403


def test_bad_signature_rejected(env):
    body = json.dumps({"object": "instagram", "entry": []}).encode()
    resp = env.client.post("/webhook", content=body, headers={"X-Hub-Signature-256": "sha256=00"})
    assert resp.status_code == 403
    assert env.ig.sent == []


def test_lead_goes_to_telegram_and_sheet(env):
    env.say("igsid_olena", "Привіт! Скільки коштує плед?")
    env.say("igsid_olena", "🛒 Замовити", payload="LEAD")
    env.say("igsid_olena", "Олена")
    env.say("igsid_olena", "067 123 45 67")
    env.say("igsid_olena", "Плед 150х200 графітовий, 1 шт")

    replies = env.ig.texts_to("igsid_olena")
    assert replies[0].startswith("Ціни:")
    assert replies[-1].startswith("Готово ✅")

    tg = env.tg.messages[-1]
    assert "Нова заявка" in tg["text"] and "@olena.home" in tg["text"] and "+38 067 123 45 67" in tg["text"]
    assert tg["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "take:igsid_olena"

    rows = list(csv.reader(env.csv.open(encoding="utf-8-sig")))
    assert rows[1][2:6] == ["Олена", "+38 067 123 45 67", "Плед 150х200 графітовий, 1 шт", "@olena.home"]
    assert rows[1][6] == "ціни"
    lead, tg_ok, sheet_ok = env.bot.db.leads()[0]
    assert tg_ok and sheet_ok


def test_repeated_webhook_is_ignored(env):
    env.say("u1", "скільки коштує плед?", mid="same")
    env.say("u1", "скільки коштує плед?", mid="same")
    assert len(env.ig.texts_to("u1")) == 1


def test_own_echo_ignored_human_echo_pauses_bot(env):
    env.say("u1", "скільки коштує плед?")
    own = env.ig.sent[-1]["message_id"]
    env.echo("u1", env.ig.sent[-1]["message"]["text"], own)
    assert env.bot.db.get("u1").mode.value == "bot"

    env.echo("u1", "Добрий день! Плед є, можу надіслати фото", "m_manager_1")
    assert env.bot.db.get("u1").mode.value == "human"
    env.say("u1", "так, надішліть")
    assert len(env.ig.texts_to("u1")) == 1  # бот промолчал


def test_handover_and_release_from_telegram(env):
    env.say("u1", "покличте менеджера")
    note = env.tg.messages[-1]
    assert "Клієнт чекає менеджера" in note["text"]
    env.say("u1", "алло")
    assert len(env.ig.texts_to("u1")) == 1

    update = {
        "callback_query": {
            "id": "cb1",
            "data": "release:u1",
            "message": {"message_id": 100, "chat": {"id": -100}, "text": "..."},
        }
    }
    bad = env.client.post("/telegram/webhook", json=update)
    assert bad.status_code == 403
    ok = env.client.post("/telegram/webhook", json=update, headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"})
    assert ok.status_code == 200
    assert env.bot.db.get("u1").mode.value == "bot"
    assert [m for m, _ in env.tg.calls][-2:] == ["answerCallbackQuery", "editMessageText"]
    env.say("u1", "доставка скільки?")
    assert env.ig.texts_to("u1")[-1].startswith("Відправляємо")


def test_no_messages_outside_24h_window(env):
    env.say("u1", "", payload="LEAD")
    env.clock.advance(hours=25)
    stats = env.client.post("/admin/followups", headers={"X-Admin-Token": "admin"}).json()
    assert stats == {"sent": 0, "window_closed": 1}
    assert len(env.ig.texts_to("u1")) == 1


def test_followup_inside_window(env):
    env.say("u1", "", payload="LEAD")
    env.say("u1", "Макс")
    env.clock.advance(hours=3)
    stats = env.client.post("/admin/followups", headers={"X-Admin-Token": "admin"}).json()
    assert stats == {"sent": 1, "window_closed": 0}
    assert env.ig.texts_to("u1")[-1].startswith("Макс, ви не завершили")


def test_operator_reply_windows(env):
    headers = {"X-Admin-Token": "admin"}
    env.say("u1", "є сірий плед?")
    r = env.client.post("/admin/conversations/u1/reply", json={"text": "Так, є"}, headers=headers)
    assert r.json() == {"sent": True, "window": "standard"}
    env.clock.advance(hours=30)
    r = env.client.post("/admin/conversations/u1/reply", json={"text": "Нагадую про плед"}, headers=headers)
    assert r.json()["window"] == "HUMAN_AGENT"
    assert env.ig.sent[-1]["tag"] == "HUMAN_AGENT"
    env.clock.advance(days=7)
    r = env.client.post("/admin/conversations/u1/reply", json={"text": "?"}, headers=headers)
    assert r.status_code == 409


def test_admin_requires_token(env):
    assert env.client.get("/admin/conversations").status_code == 401
    env.say("u1", "привіт")
    rows = env.client.get("/admin/conversations", headers={"X-Admin-Token": "admin"}).json()
    assert rows[0]["igsid"] == "u1" and rows[0]["window_open"]


def test_messages_from_own_account_ignored(env):
    env.say(ACCOUNT, "тест")
    assert env.ig.sent == []

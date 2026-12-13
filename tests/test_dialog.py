from datetime import UTC, datetime, timedelta

from direct_bot import dialog
from direct_bot.models import Conversation, LeadStep, Mode

NOW = datetime(2025, 12, 10, 10, 0, tzinfo=UTC)


def say(conv, sc, text, payload=None, now=NOW, attachment=False):
    return dialog.handle_message(conv, text, payload, now, sc, attachment)


def test_first_unknown_message_gets_greeting(sc):
    d = say(Conversation("u1"), sc, "ммм")
    assert d.intent == "greeting"
    assert len(d.messages[0].quick_replies) == 5


def test_full_lead(sc):
    c = Conversation("u1")
    say(c, sc, "скільки коштує плед?")
    d = say(c, sc, "", payload="LEAD")
    assert c.mode is Mode.LEAD and c.lead_step is LeadStep.NAME
    d = say(c, sc, "Олена")
    assert c.lead_step is LeadStep.PHONE and "Олена" in d.messages[0].text
    d = say(c, sc, "067 123 45 67")
    assert c.lead_step is LeadStep.WANT
    d = say(c, sc, "Плед 150х200 графіт")
    assert d.lead is not None
    assert (d.lead.name, d.lead.phone, d.lead.want) == ("Олена", "+380671234567", "Плед 150х200 графіт")
    assert d.lead.interests == ["price"]
    assert c.mode is Mode.BOT
    assert "сьогодні працюємо до 19:00" in d.messages[0].text


def test_phone_in_free_text_starts_lead_and_skips_known(sc):
    c = Conversation("u2")
    d = say(c, sc, "Мене звати Ірина, мій номер 0501112233, передзвоніть")
    assert c.name == "Ірина" and c.phone == "+380501112233"
    assert c.lead_step is LeadStep.WANT
    assert d.messages[0].text.startswith("Що саме")


def test_question_during_lead_is_answered_and_step_repeated(sc):
    c = Conversation("u3")
    say(c, sc, "", payload="LEAD")
    say(c, sc, "Андрій")
    d = say(c, sc, "а доставка скільки йде?")
    assert len(d.messages) == 2
    assert "Новою поштою" in d.messages[0].text
    assert "номер телефону" in d.messages[1].text
    assert c.lead_step is LeadStep.PHONE


def test_bad_phone_three_times_goes_to_human(sc):
    c = Conversation("u4")
    say(c, sc, "", payload="LEAD")
    say(c, sc, "Макс")
    say(c, sc, "не скажу")
    say(c, sc, "123")
    d = say(c, sc, "ну навіщо")
    assert d.handover and c.mode is Mode.HUMAN


def test_cancel_lead(sc):
    c = Conversation("u5")
    say(c, sc, "", payload="LEAD")
    d = say(c, sc, "ні, скасувати")
    assert c.mode is Mode.BOT and d.intent == "lead_cancel"


def test_human_pause_and_expiry(sc):
    c = Conversation("u6")
    d = say(c, sc, "покличте менеджера")
    assert d.handover and c.mode is Mode.HUMAN
    assert say(c, sc, "алло?", now=NOW + timedelta(hours=1)).messages == []
    d = say(c, sc, "скільки коштує плед?", now=NOW + timedelta(hours=13))
    assert c.mode is Mode.BOT and d.intent == "price"


def test_offhours_handover_mentions_next_open(sc):
    c = Conversation("u7")
    night = datetime(2025, 12, 10, 19, 30, tzinfo=UTC)
    d = say(c, sc, "мені потрібен менеджер", now=night)
    assert "завтра з 09:00" in d.messages[0].text


def test_two_misses_offer_manager(sc):
    c = Conversation("u8")
    say(c, sc, "привіт")
    assert say(c, sc, "ыыы").intent == "unknown"
    d = say(c, sc, "ъъъ")
    assert ("🙋 Так, менеджера", "MANAGER") in d.messages[0].quick_replies


def test_photo_goes_to_manager(sc):
    c = Conversation("u9")
    d = say(c, sc, "", attachment=True)
    assert d.handover == "клієнт надіслав фото або файл"


def test_followup_inside_and_outside_window(sc):
    a = Conversation("a", mode=Mode.LEAD, lead_step=LeadStep.PHONE, last_user_at=NOW)
    b = Conversation("b", mode=Mode.LEAD, lead_step=LeadStep.PHONE, last_user_at=NOW - timedelta(hours=25))
    assert dialog.followup(a, NOW + timedelta(hours=1), sc) is None
    assert dialog.followup(a, NOW + timedelta(hours=3), sc) == "send"
    assert dialog.followup(a, NOW + timedelta(hours=4), sc) is None  # только один раз
    assert dialog.followup(b, NOW, sc) == "window_closed"


def test_order_words_start_lead(sc):
    c = Conversation("u10")
    d = say(c, sc, "Хочу замовити дві подушки")
    assert c.mode is Mode.LEAD and d.intent == "lead"
    assert "Як до вас звертатися" in d.messages[0].text

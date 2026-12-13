from datetime import UTC, datetime

import pytest


@pytest.mark.parametrize(
    "text,intent",
    [
        ("Скільки коштує плед?", "price"),
        ("сколько стоит комплект", "price"),
        ("Доставка в Луцьк скільки йде?", "delivery"),
        ("Відправляєте Новою поштою?", "delivery"),
        ("а є в наявності сірий?", "stock"),
        ("Ви працюєте зараз?", "hours"),
        ("можна оплатити карткою?", "payment"),
        ("хочу повернути товар", "returns"),
        ("Привіт", "greeting"),
    ],
)
def test_match(sc, text, intent):
    assert sc.match(text).id == intent


def test_phrase_beats_stem(sc):
    # «скільки коштує» (цена) + «доставка»: побеждает доставка с фразой «нова пошта»
    assert sc.match("скільки коштує доставка нова пошта").id == "delivery"


def test_greeting_loses_to_real_question(sc):
    assert sc.match("Привіт! Яка ціна на подушки?").id == "price"


def test_no_match(sc):
    assert sc.match("ываыва") is None


def test_wants_human(sc):
    assert sc.wants_human("Покличте менеджера, будь ласка")
    assert sc.wants_human("можно живого человека?")
    assert not sc.wants_human("скільки коштує плед")


def test_hours(sc):
    wed_noon = datetime(2025, 12, 10, 10, 0, tzinfo=UTC)  # 12:00 Киев
    wed_night = datetime(2025, 12, 10, 19, 30, tzinfo=UTC)  # 21:30
    sat_eve = datetime(2025, 12, 13, 15, 0, tzinfo=UTC)  # сб 17:00
    assert sc.is_open(wed_noon)
    assert not sc.is_open(wed_night)
    assert sc.describe_next_open(wed_night) == "завтра з 09:00"
    assert sc.describe_next_open(sat_eve) == "у понеділок з 09:00"
    assert sc.hours_status(wed_noon) == "Так, зараз працюємо до 19:00."

import pytest

from direct_bot.extract import clean_name, find_name, find_phone, format_phone


@pytest.mark.parametrize(
    "text,phone",
    [
        ("мій номер 067 123 45 67", "+380671234567"),
        ("+38(050)111-22-33 передзвоніть", "+380501112233"),
        ("380931234567", "+380931234567"),
        ("8 063 000 11 22", "+380630001122"),
        ("плед 150х200, 2 шт", None),
    ],
)
def test_find_phone(text, phone):
    assert find_phone(text) == phone


def test_names():
    assert find_name("Добрий день, мене звати Ірина") == "Ірина"
    assert find_name("Меня зовут андрей") == "Андрей"
    assert clean_name("олена") == "Олена"
    assert clean_name("Олена Коваль") == "Олена Коваль"
    assert clean_name("а скільки доставка до Львова?") is None
    assert clean_name("12345") is None


def test_format_phone():
    assert format_phone("+380671234567") == "+38 067 123 45 67"

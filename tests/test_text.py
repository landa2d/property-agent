import datetime as dt

import pytest

from data.generator.text import date_long, date_num, date_words, eur, eur_words, roman, words


@pytest.mark.parametrize(
    ("n", "expected"),
    [
        (1, "uno"),
        (16, "dieciséis"),
        (21, "veintiuno"),
        (30, "treinta"),
        (42, "cuarenta y dos"),
        (100, "cien"),
        (101, "ciento uno"),
        (750, "setecientos cincuenta"),
        (1150, "mil ciento cincuenta"),
        (2025, "dos mil veinticinco"),
        (21000, "veintiún mil"),
        (3400, "tres mil cuatrocientos"),
    ],
)
def test_words(n, expected):
    assert words(n) == expected


def test_money():
    assert eur(1150) == "1.150 €"
    assert eur(870) == "870 €"
    assert eur_words(1600) == "MIL SEISCIENTOS EUROS"
    assert eur_words(21) == "VEINTIÚN EUROS"
    assert eur_words(1001) == "MIL UN EUROS"


def test_dates_and_numbering():
    assert date_long(dt.date(2025, 9, 1)) == "1 de septiembre de 2025"
    assert date_num(dt.date(2025, 9, 1)) == "01/09/2025"
    assert date_words(dt.date(2024, 11, 1)) == "uno de noviembre de dos mil veinticuatro"
    assert [roman(n) for n in (1, 4, 9, 14)] == ["I", "IV", "IX", "XIV"]

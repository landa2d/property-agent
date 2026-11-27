import datetime as dt

import pytest

from data.generator.text import date_long, date_num, eur, eur_words, ordinal, roman, words


@pytest.mark.parametrize(
    ("n", "expected"),
    [
        (0, "zero"),
        (15, "fifteen"),
        (30, "thirty"),
        (42, "forty-two"),
        (100, "one hundred"),
        (750, "seven hundred fifty"),
        (1150, "one thousand one hundred fifty"),
        (3400, "three thousand four hundred"),
    ],
)
def test_words(n, expected):
    assert words(n) == expected


def test_money_and_dates():
    assert eur(1150) == "€1,150"
    assert eur_words(1600) == "ONE THOUSAND SIX HUNDRED EUROS"
    assert [ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22)] == [
        "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd",
    ]  # fmt: skip
    assert [roman(n) for n in (1, 4, 9, 14)] == ["I", "IV", "IX", "XIV"]
    assert date_long(dt.date(2025, 9, 1)) == "1 September 2025"
    assert date_num(dt.date(2025, 9, 1)) == "01/09/2025"

"""Deterministic Spanish text helpers used as Jinja filters by the clause library (D12)."""

import datetime as dt

_UNITS = [
    "cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve",
    "diez", "once", "doce", "trece", "catorce", "quince", "dieciséis", "diecisiete",
    "dieciocho", "diecinueve", "veinte", "veintiuno", "veintidós", "veintitrés",
    "veinticuatro", "veinticinco", "veintiséis", "veintisiete", "veintiocho", "veintinueve",
]  # fmt: skip
_TENS = ["", "", "", "treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa"]
_HUNDREDS = [
    "", "ciento", "doscientos", "trescientos", "cuatrocientos", "quinientos",
    "seiscientos", "setecientos", "ochocientos", "novecientos",
]  # fmt: skip
_ORDINAL_WORDS = [
    "PRIMERA", "SEGUNDA", "TERCERA", "CUARTA", "QUINTA", "SEXTA", "SÉPTIMA", "OCTAVA",
    "NOVENA", "DÉCIMA", "UNDÉCIMA", "DUODÉCIMA", "DECIMOTERCERA", "DECIMOCUARTA",
    "DECIMOQUINTA", "DECIMOSEXTA", "DECIMOSÉPTIMA", "DECIMOCTAVA", "DECIMONOVENA", "VIGÉSIMA",
]  # fmt: skip
_MONTHS = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
    "septiembre", "octubre", "noviembre", "diciembre",
]  # fmt: skip


def _apocope(w: str) -> str:
    """'uno' -> 'un' before a noun or 'mil': veintiún euros, treinta y un mil."""
    if w.endswith("veintiuno"):
        return w[: -len("veintiuno")] + "veintiún"
    if w.endswith("uno"):
        return w[:-3] + "un"
    return w


def words(n: int) -> str:
    """0 <= n < 1,000,000 in Spanish words: 1150 -> 'mil ciento cincuenta'."""
    if not 0 <= n < 1_000_000:
        raise ValueError(f"out of range: {n}")
    if n < 30:
        return _UNITS[n]
    if n < 100:
        tens, rest = divmod(n, 10)
        return _TENS[tens] + (f" y {_UNITS[rest]}" if rest else "")
    if n < 1000:
        if n == 100:
            return "cien"
        hundreds, rest = divmod(n, 100)
        return _HUNDREDS[hundreds] + (f" {words(rest)}" if rest else "")
    thousands, rest = divmod(n, 1000)
    head = "mil" if thousands == 1 else f"{_apocope(words(thousands))} mil"
    return head + (f" {words(rest)}" if rest else "")


def eur(n: int) -> str:
    return f"{n:,}".replace(",", ".") + " €"


def eur_words(n: int) -> str:
    return f"{_apocope(words(n))} euros".upper()


def ordinal_word(n: int) -> str:
    return _ORDINAL_WORDS[n - 1]


def roman(n: int) -> str:
    out = ""
    for value, sym in ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= value:
            out += sym
            n -= value
    return out


def date_long(d: dt.date) -> str:
    return f"{d.day} de {_MONTHS[d.month - 1]} de {d.year}"


def date_num(d: dt.date) -> str:
    return f"{d.day:02d}/{d.month:02d}/{d.year}"


def date_words(d: dt.date) -> str:
    """Notarial style: 'uno de noviembre de dos mil veinticuatro'."""
    return f"{words(d.day)} de {_MONTHS[d.month - 1]} de {words(d.year)}"


def names(people: list) -> str:
    items = [p.name for p in people]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " y " + items[-1]


FILTERS = {
    "words": words,
    "eur": eur,
    "eur_words": eur_words,
    "date_long": date_long,
    "date_num": date_num,
    "date_words": date_words,
    "names": names,
}

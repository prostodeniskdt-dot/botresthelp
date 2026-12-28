"""Inventory catalogue, input and reports. Amounts are millionths of the sheet unit."""

import re
from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill
from rapidfuzz.fuzz import ratio

FORM = Path(__file__).with_suffix(".xlsx")
PLACES = (
    "Основной бар",
    "Склад",
    "Плюсовая камера",
    "Минусовая камера",
    "Коридор",
    "Холодильник в основном зале",
)
SCALE = 10**6


@dataclass(frozen=True)
class Product:
    sheet: str
    row: int
    group: str
    name: str
    unit: str

    @property
    def hint(self):
        extra = ""
        if "В АСС" in self.name.upper():
            extra = "\nСложите все вкусы и марки этой строки с указанной фасовкой."
        if self.unit == "кг":
            extra += "\nМожно в граммах, например 250 г."
        if self.unit == "л":
            extra += "\nНапример, 1,6 л, 700 мл или 2 бутылки по 0,7."
        return f"{self.name} ({self.unit}){extra}"


def catalogue():
    result = {}
    for sheet in load_workbook(FORM):
        group = None
        for row, (section, _, code, _, name, unit, *_) in enumerate(sheet.values, 1):
            if not name or name == "Наименование":
                continue
            group = section or group
            if (
                not group
                or not code
                or code in result
                or unit not in ("л", "кг", "шт", "порц")
            ):
                raise ValueError(f"Проверьте бланк {sheet.title} {row}")
            result[str(code)] = Product(sheet.title, row, group, name.strip(), unit)
    return result


ITEMS = catalogue()
WORDS = {
    "martini": "мартини",
    "bianco": "бианко",
    "fiero": "фиеро",
    "rosso": "россо",
    "бьянко": "бианко",
    "бянко": "бианко",
    "фьеро": "фиеро",
    "фиера": "фиеро",
    "ягер": "ягермайстер",
    "егерь": "ягермайстер",
    "егермайстер": "ягермайстер",
    "jager": "ягермайстер",
    "jagermeister": "ягермайстер",
    "jack": "джек",
    "daniels": "дениалс",
    "дэниэлс": "дениалс",
    "денилс": "дениалс",
    "aperol": "апероль",
    "campari": "кампари",
    "bacardi": "бакарди",
    "prosecco": "просекко",
    "brut": "брют",
    "coca": "кока",
    "cola": "кола",
    "колу": "кола",
    "кокакола": "кока кола",
    "триплсек": "трипл сек",
    "бомбейка": "бомбей",
    "ассортименте": "асс те",
}


def norm(text):
    words = re.findall(
        r"[а-яa-z0-9]+",
        text.lower().replace("ё", "е").replace("ä", "a").replace("п/ф", "пф"),
    )
    return " ".join(WORDS.get(w, w) for w in words)


NAMES = {k: norm(p.name) for k, p in ITEMS.items()}


def search(text):
    q = norm(text)
    if not q:
        return False, []
    if q in ITEMS:
        return True, [q]
    exact = [k for k, n in NAMES.items() if q == n]
    if exact:
        return len(exact) == 1, exact
    tokens = q.split()
    matches = [k for k, n in NAMES.items() if all(t in n.split() for t in tokens)]
    if matches:
        return len(matches) == 1, matches

    def score(k):
        words = NAMES[k].split()
        scores = [max(ratio(t, w) for w in words) for t in tokens]
        return 0.6 * max(scores) + 0.4 * sum(scores) / len(tokens)

    ranked = sorted(((score(k), k) for k in NAMES), reverse=True)
    return False, [k for s, k in ranked[:6] if s >= max(68, ranked[0][0] - 12)]


NUM = r"\d{1,7}(?:[.,]\d{1,6})?"
UNIT = r"мл|миллилитр(?:а|ов)?|л(?:итр(?:а|ов)?)?|кг|килограмм(?:а|ов)?|г(?:р|рамм(?:а|ов)?)?|шт(?:ук[аи]?)?|порц(?:ия|ии|ий)?|бут(?:ыл(?:ка|ки|ок))?"
DIGITS = {
    "ноль": "0",
    "один": "1",
    "одна": "1",
    "два": "2",
    "две": "2",
    "три": "3",
    "четыре": "4",
    "пять": "5",
    "шесть": "6",
    "семь": "7",
    "восемь": "8",
    "девять": "9",
    "десять": "10",
    "полтора": "1.5",
    "полторы": "1.5",
}


def numeric(text):
    text = re.sub(r"\b[а-я]+\b", lambda m: DIGITS.get(m[0], m[0]), text.lower().strip())
    text = re.sub(r"(\d) с половиной", r"\1.5", text)
    return re.sub(r"(\d) и (\d)\b", r"\1.\2", text)


def split_line(line):
    if norm(line) in NAMES.values():
        return line, None
    m = re.fullmatch(
        rf"(.+?)\s+((?:\d+\s*(?:бут\w*\.?\s*по|[xх×*])\s*)?{NUM}\s*(?:{UNIT})?\.?)",
        numeric(line),
    )
    return m.groups() if m else (line, None)


def quantity(text, unit):
    m = re.fullmatch(
        rf"(?:(\d{{1,5}})\s*(?:бут\w*\.?\s*по|[xх×*])\s*)?({NUM})\s*({UNIT})?\.?",
        numeric(text),
    )
    if not m:
        raise ValueError
    count, number, suffix = m.groups()
    if count and unit != "л":
        raise ValueError
    value = Decimal(number.replace(",", ".")) * int(count or 1)
    if suffix:
        if suffix.startswith(("мл", "милли")):
            source = "л"
            value /= 1000
        elif suffix.startswith("г"):
            source = "кг"
            value /= 1000
        elif suffix.startswith("бут"):
            source = "шт"
        else:
            source = next(
                u
                for u in ("кг", "л", "шт", "порц")
                if suffix.startswith(u) or (u == "кг" and suffix.startswith("кило"))
            )
        if source != unit:
            raise ValueError
    if unit in ("шт", "порц") and value != int(value):
        raise ValueError
    if value > 9999999 or value * SCALE != int(value * SCALE):
        raise ValueError
    return int(value * SCALE)


def fmt(n):
    return f"{n / SCALE:.6f}".rstrip("0").rstrip(".").replace(".", ",")


def totals(rows):
    result = {}
    for r in rows:
        result.setdefault(r["code"], [None] * len(PLACES))
        values = result[r["code"]]
        i = r["place"]
        values[i] = (values[i] or 0) + r["amount"]
    return result


def total(values):
    return sum(v or 0 for v in values)


def reports(data, missing=False):
    heading = "🔎 Не посчитано, перепроверьте" if missing else "📋 Остатки"
    lines = [
        f"{heading} · {len(ITEMS) - len(data) if missing else len(data)} из {len(ITEMS)}"
    ]
    group = None
    for k, p in ITEMS.items():
        if (k in data) == missing:
            continue
        if p.group != group:
            group = p.group
            lines.append("\n" + group)
        lines.append(
            p.name
            + (f" ({p.unit})" if missing else f" — {fmt(total(data[k]))} {p.unit}")
        )
    return lines


def excel(data, date):
    book = load_workbook(FORM)
    for s in book:
        s["B4"] = date
    detail = book.create_sheet("По местам")
    detail.append(["Группа", "Наименование", "Ед.", *PLACES, "Итого"])
    for k, p in ITEMS.items():
        values = data.get(k, [None] * len(PLACES))
        amount = total(values) / SCALE if k in data else None
        book[p.sheet].cell(p.row, 7).value = amount
        detail.append(
            [
                p.group,
                p.name,
                p.unit,
                *[v / SCALE if v is not None else None for v in values],
                amount,
            ]
        )
    detail.freeze_panes = "D2"
    detail.auto_filter.ref = detail.dimensions
    for col, width in zip("ABCDEFGHIJ", [32, 65, 8, 19, 14, 23, 23, 16, 34, 15]):
        detail.column_dimensions[col].width = width
    for cell in detail[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor="145664")
    out = BytesIO()
    book.save(out)
    return out.getvalue()

"""Read The B-Side Sessions manual. Quantities in B and C are independent."""

import re
from contextlib import closing
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile

from openpyxl import load_workbook

VOL = re.compile(r"VOL\.?\s*(\d{1,4})\s*[-–—]\s*(.+)", re.IGNORECASE)
HEADING = re.compile(r"^\d{1,2}\s*/")
LIMIT = 3_000_000


def cell(x):
    return " ".join(str(x).split()) if x is not None else ""


def amount(x):
    value = cell(x).replace(",", ".")
    if not re.fullmatch(r"\d{1,5}(?:\.\d{1,6})?", value) or Decimal(value) <= 0:
        raise ValueError("Не заполнена дозировка. Проверьте числа в столбцах B и C.")
    return format(Decimal(value).normalize(), "f").replace(".", ",")


def text_rows(rows):
    return [
        [cell(r[0]), cell(r[1])]
        for r in rows
        if r[0]
        and r[1]
        and not r[2]
        and "↗" not in str(r[1])
        and "http" not in str(r[1])
    ]


def drink_name(title):
    # ATTO I — HUGO, 01 GIORNO / ДЕНЬ — SPRITZ BIANCO, or 01 GARIBALDI / ...
    title = re.split(r"\s{4,}(?:ЛЁГКИЙ|КРЕПКИЙ|СРЕДНИЙ)", title)[0]
    name = title.split("—")[-1].split("/")[0]
    name = re.sub(r"^\d+\s+", "", cell(name))
    return name.title().replace("’S ", "’s ")


def parse_drink(rows, index):
    name = drink_name(rows[0][0])
    pairs = text_rows(rows[1:index])
    try:
        end = next(
            i
            for i in range(index + 1, len(rows))
            if cell(rows[i][0]).lower().startswith("жидкая закладка")
        )
    except StopIteration:
        raise ValueError(f"{name} · не найдена строка «Жидкая закладка».") from None
    formula = []
    for item, full, mini, _, unit, note in rows[index + 1 : end + 1]:
        if not item or not unit:
            raise ValueError(f"{name} · проверьте название и единицу ингредиента.")
        formula.append([cell(item), amount(full), amount(mini), cell(unit), cell(note)])
    if sum(len(r[0]) + len(r[3]) + 32 for r in formula) > 1300:
        raise ValueError(f"{name} · слишком длинный список ингредиентов.")
    method = text_rows(rows[end + 1 :])
    if not name or len(formula) < 2 or not method:
        raise ValueError("Проверьте название, состав и способ приготовления.")
    components = [
        f"{cell(r[0])} — {cell(r[1])}"
        for r in rows[end + 1 :]
        if cell(r[1]).endswith("%") and r[2]
    ]
    if components:
        method = [
            [
                "Микс ССЛиЛ",
                " · ".join(components)
                + ". Уже входит в закладку, повторно не добавлять.",
            ]
            if k == "Микс на смену"
            else [k, v]
            for k, v in method
        ]
    service = [p for p in method if p[0].lower().startswith("фраза")]
    method = [p for p in method if p not in service]
    status = [
        p
        for p in pairs
        if p[0]
        .lower()
        .startswith(("статус", "рабочая версия", "какой рецепт", "важно для"))
    ]
    return {
        "name": name,
        "formula": formula,
        "method": method,
        "status": status,
        "story": [p for p in pairs if p not in status] + service,
    }


def parse_sheet(rows):
    match = VOL.fullmatch(cell(rows[0][0]))
    if not match:
        raise ValueError("Первую строку начните с VOL. и номера выпуска.")
    number, title = match.groups()
    blocks = [i for i, r in enumerate(rows) if cell(r[0]).lower() == "ингредиент"]
    if len(blocks) != 3:
        raise ValueError("Нужны три таблицы с заголовком «Ингредиент».")
    starts = []
    for i in blocks:
        if not cell(rows[i][1]).lower().startswith("полн") or not cell(
            rows[i][2]
        ).lower().startswith("мини"):
            raise ValueError("В столбце B нужна полная порция, в C — мини-порция.")
        start = next(
            (j for j in range(i - 1, 3, -1) if rows[j][0] and not rows[j][1]), None
        )
        if start is None or HEADING.match(cell(rows[start][0])):
            raise ValueError("Укажите название перед каждой техкартой.")
        starts.append(start)
    breaks = [
        i
        for i in range(blocks[-1] + 1, len(rows))
        if HEADING.match(cell(rows[i][0])) and not rows[i][1]
    ]
    ends = starts[1:] + [breaks[0] if breaks else len(rows)]
    drinks = [
        parse_drink(rows[start:end], head - start)
        for start, end, head in zip(starts, ends, blocks)
    ]
    if len({d["name"] for d in drinks}) != 3:
        raise ValueError("Проверьте названия трёх коктейлей.")
    context = text_rows(rows[4 : starts[0]])
    shift = []
    speech = []
    for start, end in zip(breaks, breaks[1:] + [len(rows)]):
        label = cell(rows[start][0]).lower()
        if "смен" in label:
            shift += text_rows(rows[start + 1 : end])
        elif "текст" in label or "рассказ" in label:
            for pair in text_rows(rows[start + 1 : end]):
                if (
                    pair[0]
                    .lower()
                    .startswith(
                        (
                            "анонс",
                            "промпт",
                            "три сторис",
                            "бирдекель",
                            "текст на обороте",
                        )
                    )
                ):
                    break
                speech.append(pair)
    if not speech:
        speech = [
            p
            for p in context + shift
            if p[0].lower().startswith(("логика", "роль", "спросить", "официант"))
        ]
    if not context or not shift:
        raise ValueError("В выпуске нужны история и раздел подготовки к смене.")
    if (
        len(title) > 70
        or any(len(cell(r[0])) > 180 for r in rows if r[1])
        or any(len(d["name"]) > 60 for d in drinks)
        or any(len(cell(v)) > 1400 for row in rows for v in row)
    ):
        raise ValueError("Сократите длинные ячейки мануала.")
    return {
        "number": int(number),
        "title": title.title(),
        "context": context,
        "shift": shift,
        "speech": speech,
        "drinks": drinks,
    }


def read_manual(content, number=None):
    if len(content) > LIMIT:
        raise ValueError("Файл больше 3 МБ.")
    with ZipFile(BytesIO(content)) as archive:
        if sum(i.file_size for i in archive.infolist()) > 30_000_000:
            raise ValueError("Слишком большой файл.")
    with closing(
        load_workbook(
            BytesIO(content), read_only=True, data_only=True, keep_links=False
        )
    ) as book:
        choices = {}
        issue = None
        for sheet in book:
            header = cell(sheet["A1"].value)
            match = VOL.fullmatch(header)
            if not match:
                continue
            n = int(match[1])
            if n in choices:
                raise ValueError("В мануале повторяется номер выпуска.")
            choices[n] = match[2].title()[:70]
            if n == number:
                rows = list(sheet.iter_rows(max_col=6, max_row=400, values_only=True))
                issue = parse_sheet(rows)
                if len(str(issue)) > 60000:
                    raise ValueError("Выпуск слишком большой.")
        if not choices or (number is not None and number not in choices):
            raise ValueError("Нет листа с заголовком VOL. 01 — Название в A1.")
        return choices if number is None else issue

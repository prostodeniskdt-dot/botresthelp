"""КЭП runs entirely in private chat and has no reporting or group destination."""

import json
from html import escape
from io import BytesIO
from pathlib import Path

from aiogram.exceptions import TelegramAPIError
from aiogram.types import FSInputFile

from bot.content import (
    BTN_BACK,
    BTN_CLOSING,
    BTN_LIBRARY,
    BTN_LINE,
    BTN_OPENING,
    BTN_TRAINING,
    BTN_TTK,
)
from bot.handlers import kef_guide, kitchen, specials, walls
from bot.handlers.classic_photos import send_reference
from bot.handlers.venues import MENU, PAGE
from bot.renderers.kep_cocktails import TABS, cocktail_views, family, photo_path
from bot.specials import LIMIT as MANUAL_LIMIT
from bot.venues import database

TRAIN = BTN_TRAINING
KEYS = [
    [specials.BUTTON],
    [BTN_OPENING, BTN_CLOSING],
    [BTN_LINE, BTN_TTK],
    [BTN_LIBRARY, TRAIN],
    [BTN_BACK],
]
LISTS = {
    "open": (
        BTN_OPENING,
        [
            "Открыть смену",
            "Разложить коврики",
            "Заполнить холодильники",
            "Подготовить станцию",
            "Подготовить нарезку",
            "Пополнить крепкий алкоголь, вина и пиво",
            "Пролить пиво и учесть расход",
            "Подготовить кофемашину",
            "Пополнить настойки",
            "Разнести заготовки по станциям",
            "Проверить маркировку настоек, вин, кордиалов и нарезки",
        ],
    ),
    "close": (
        BTN_CLOSING,
        [
            "Разобрать и вымыть станцию и пилстоп",
            "Протереть столы, блендер и плиту",
            "Очистить гриндер и кофемашину",
            "Пополнить настойки",
            "Заполнить холодильники",
            "Пополнить чай",
            "Протереть дверцы и стекло холодильников",
            "Вымыть полы",
            "Вымыть инвентарь и сдать коврики на мойку",
            "Проверить остатки фруктов, овощей и трав",
            "Передать следующей смене незавершённые дела",
        ],
    ),
    "line": (BTN_LINE, ["Пополнить вино", "Пополнить молоко", "Пополнить настойки"]),
}
SECTIONS = {
    "lib": (
        "📚 Библиотека",
        {
            "histories": "🍸 Классические коктейли",
            "walls": "🎸 Музыканты на стенах",
            "stories": "🍸 Коктейли и музыка",
            "concept": "💿 Концепция и винил",
            "service": "💬 Сервис и работа за баром",
        },
    ),
    "ttk": (
        "📋 ТТК",
        {
            "author": "Авторские коктейли",
            "classic": "Классические коктейли",
            "soft": "Безалкогольные напитки",
            "infusions": "Настойки",
            "prep": "Полуфабрикаты и заготовки",
            "decor": "Гарниши",
        },
    ),
    "train": (
        TRAIN,
        {
            "course": "План обучения",
            "quiz": "Самопроверка",
            "practice": "🍸 Классика · тренировка",
        },
    ),
}
ALIASES = {"histories": "classic", "practice": "classic"}
GROUP = {key: group for group, (_, sections) in SECTIONS.items() for key in sections}
START = {BTN_LIBRARY: "lib", BTN_TTK: "ttk", TRAIN: "train"}
START.update({name: kind for kind, (name, _) in LISTS.items()})


def parse_cards(raw):
    obj = json.loads(raw)
    if not isinstance(obj, dict) or obj.get("format") != "kep-v1":
        raise ValueError
    cards = obj["cards"]
    if not isinstance(cards, list) or not 1 <= len(cards) <= 1000:
        raise ValueError
    result = []
    for c in cards:
        row = tuple(c[k].strip() for k in ("section", "title", "body"))
        if (
            row[0] not in GROUP
            or row[0] in ALIASES
            or not 1 <= len(row[1]) <= 250
            or not 1 <= len(row[2]) <= 3550
        ):
            raise ValueError
        result.append(row)
    if len({r[:2] for r in result}) != len(result):
        raise ValueError
    return result


async def read_pack(bot, document):
    if (document.file_size or 0) > 2_000_000:
        raise ValueError
    buf = BytesIO()
    await bot.download(document, destination=buf)
    return parse_cards(buf.getvalue())


SEED = Path(__file__).resolve().parents[1] / "kep_seed.json"


# Apply each content release once. Later admin imports survive restarts.
SEED_VERSION = 2


def ensure_seed():
    """Add missing cards without replacing existing IDs, edits or photos."""
    rows = parse_cards(SEED.read_bytes())
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS kep_releases(version INTEGER PRIMARY KEY)"
        )
        if not db.execute(
            "INSERT OR IGNORE INTO kep_releases(version) VALUES (?)", (SEED_VERSION,)
        ).rowcount:
            return 0
        existing = {
            (section, normal(title))
            for section, title in db.execute("SELECT section, title FROM cards")
        }
        missing = [row for row in rows if (row[0], normal(row[1])) not in existing]
        insert_pack(db, missing)
        return len(missing)


def insert_pack(db, rows):
    # Positive IDs belong to manual cards. Old inline buttons reference the negative IDs.
    last = db.execute("SELECT COALESCE(MIN(id), 0) FROM cards WHERE id < 0").fetchone()[
        0
    ]
    db.executemany(
        "INSERT INTO cards(id,section,title,body) VALUES(?,?,?,?)",
        [(last - i, *row) for i, row in enumerate(rows, 1)],
    )


def replace_pack(rows):
    with database() as db:
        db.execute("DELETE FROM cards WHERE id<0")
        insert_pack(db, rows)


async def checklist(ui, kind, step=None):
    title, items = LISTS[kind]
    with database() as db:
        row = db.execute(
            "SELECT marked FROM checks WHERE uid=? AND kind=?", (ui.uid, kind)
        ).fetchone()
        marked = set(json.loads(row[0])) if row else set()
        if step == "reset":
            marked.clear()
        elif step is not None:
            marked.symmetric_difference_update([int(step)])
        db.execute(
            "INSERT OR REPLACE INTO checks VALUES(?,?,?)",
            (ui.uid, kind, json.dumps(sorted(marked))),
        )
    status = "✅ Готово" if len(marked) == len(items) else "Отметьте выполненные пункты"
    buttons = [
        (f"tick:{kind}:{i}", ("✅ " if i in marked else "⬜ ") + name)
        for i, name in enumerate(items)
    ]
    if marked:
        buttons.append((f"new:{kind}", "Начать заново"))
    await ui.show(
        f"🎸 КЭП · {title}\n{status} · {len(marked)} из {len(items)}\nВаши отметки сохраняются до сброса.",
        buttons + [MENU],
        edit=step is not None,
    )


def normal(text):
    words = text.lower().replace("ё", "е").replace("’", "'").replace("ñ", "n").split()
    aliases = {
        "гарибальди": "garibaldi",
        "литл": "little",
        "литтл": "little",
        "итали": "italy",
        "италия": "italy",
        "нью": "new",
        "йорк": "york",
        "нью-йорк": "new york",
        "саур": "sour",
        "энросадира": "enrosadira",
        "негрони": "negroni",
        "дайкири": "daiquiri",
        "олд": "old",
        "фэшн": "fashioned",
        "маргарита": "margarita",
        "мохито": "mojito",
        "сауэр": "sour",
        "виски": "whiskey",
        "мартини": "martini",
        "апероль": "aperol",
        "шприц": "spritz",
        "спритц": "spritz",
        "колада": "colada",
        "пина": "pina",
        "лонг": "long",
        "айленд": "island",
        "манхэттен": "manhattan",
        "металлика": "metallica",
        "металика": "metallica",
        "фредди": "freddie",
        "меркьюри": "mercury",
        "леннон": "lennon",
        "битлз": "beatles",
    }
    return " ".join(aliases.get(w, w) for w in words)


def matches_for(rows, section, query="", style=""):
    group = GROUP.get(section, section)
    keys = SECTIONS[group][1] if section == group else [section]
    sources = {ALIASES.get(k, k) for k in keys}
    matches = [
        r
        for r in rows
        if r["section"] in sources and (not style or family(r["body"]) == style)
    ]
    if query:
        term = normal(query)
        matches = [
            r
            for r in matches
            if term
            in normal(r["title"] + " " + r["body"] + " " + walls.search_terms(r))
            or query.casefold() in (r["title"] + " " + r["body"]).casefold()
        ]
        matches.sort(key=lambda r: term not in normal(r["title"]))
    return matches


async def browse(ui, section, page=0, query="", style=""):
    group = GROUP.get(section, section)
    name, sections = SECTIONS[group]
    gallery = section == "walls" and not query
    with database() as db:
        rows = db.execute("SELECT * FROM cards ORDER BY id<0 DESC,abs(id)").fetchall()
    if section in SECTIONS and not query:
        buttons = [
            (
                "browse:" + k,
                f"{label} · {sum(r['section'] == ALIASES.get(k, k) for r in rows)}",
            )
            for k, label in sections.items()
        ]
        buttons.insert(0, specials.HOME)
        if section == "lib":
            buttons.insert(1, kitchen.CATALOG)
        elif section == "train":
            buttons.insert(1, kitchen.TRAINING)
            buttons[2:2] = kef_guide.ENTRIES
        hint = "Напишите название или слово для поиска."
        if ui.admin:
            hint += "\nДля обновления пришлите сюда файл KEP.json."
    else:
        matches = matches_for(rows, section, query, style)
        hint = f"Найдено · {len(matches)}" if query else sections[section]
        size = PAGE
        if gallery:
            size = len(walls.GALLERY) + len(walls.GUIDES)
            matches.sort(key=lambda r: walls.entry(r) is None)
            hint = (
                "<b>🎸 Музыканты на стенах</b>\n<i>Abbey Road Bar</i>\n\n"
                "Выберите рисунок, чтобы увидеть его в баре и узнать историю. "
                "Кнопка 📷 откроет фотографию музыканта."
            )
        buttons = [
            (f"card:{r['id']}", walls.label(r)) for r in matches[page : page + size]
        ]
        extras = specials.search(query, normal) if query and not page else []
        if extras:
            buttons = extras + buttons
            hint = f"Основная карта · {len(matches)}. Спешлы отмечены отдельно."
        if style:
            hint += " · " + style
            buttons.append(("browse:" + section, "Все коктейли"))
        elif ALIASES.get(section, section) == "classic" and len(matches) > PAGE:
            buttons.append(("families", "По семействам"))
        if section == "practice":
            hint += "\nВыберите коктейль и вспомните рецепт перед проверкой."
        if query and group == "train" and not page:
            guides = kef_guide.search_buttons(query)
            if guides:
                buttons = guides + buttons
                hint = "Выберите раздел или найденную карточку."
                extras = extras + guides
        if not matches and not extras:
            hint += "\nКарточек пока нет. Попробуйте другой запрос."
        if page:
            buttons.append((f"page:{max(0, page - size)}", "← Назад"))
        if page + size < len(matches):
            buttons.append((f"page:{page + size}", "Дальше →"))
        if ui.admin and section in GROUP and section not in ALIASES:
            buttons.append(("write:" + section, "➕ Добавить карточку"))
        buttons.append(("browse:" + group, "К разделам"))
    await ui.show(
        hint if gallery else name + " · КЭП\n" + hint,
        buttons + [MENU],
        parse_mode="HTML" if gallery else None,
        section=section,
        page=page,
        query=query,
        style=style,
    )


async def families(ui):
    section = ui.state["section"]
    with database() as db:
        rows = db.execute(
            "SELECT body FROM cards WHERE section='classic' ORDER BY id<0 DESC,abs(id)"
        )
        styles = list(dict.fromkeys(family(r["body"]) for r in rows))
    await ui.show(
        "🍸 Классические коктейли · Выберите семейство",
        [(f"family:{i}", name[:62]) for i, name in enumerate(styles)]
        + [("browse:" + section, "Все коктейли"), MENU],
        section=section,
        styles=styles,
    )


async def cocktail(ui, row, rows, tab):
    s = ui.state
    group = GROUP.get(s["section"], s["section"])
    partner = None
    photo = None
    if row["section"] in ("stories", "author"):
        other = "author" if row["section"] == "stories" else "stories"
        partner = next(
            (
                r
                for r in rows
                if r["section"] == other and normal(r["title"]) == normal(row["title"])
            ),
            None,
        )
        path = photo_path(row["title"])
        photo = FSInputFile(path) if path else None
    views = cocktail_views(row, partner)
    practice = group == "train" and row["section"] == "classic"
    if practice:
        views["recall"] = (
            f"<b>{escape(row['title'])}</b>\n\nНазовите ингредиенты и дозировки. Какой нужен бокал, лёд и гарнир?\n\nВспомните один факт из истории и опишите вкус гостю в двух словах."
        )
    default = "recipe"
    if practice:
        default = "recall"
    elif group == "lib":
        default = "history"
    active = tab or default
    if active not in views:
        active = next(iter(views))
    buttons = []
    for name, label in TABS.items():
        if name in views and name != active:
            if active == "recall" and name == "recipe":
                label = "Проверить рецепт"
            buttons.append((f"tab:{row['id']}:{name}", label))
    if practice:
        deck = [
            r["id"]
            for r in matches_for(rows, s["section"], s["query"], s.get("style", ""))
            if r["section"] == "classic"
        ]
        if row["id"] in deck and len(deck) > 1:
            i = deck.index(row["id"])
            if s["section"] == "practice":
                s["page"] = (i // PAGE) * PAGE
            buttons.append(
                (
                    f"next:{deck[(i + 1) % len(deck)]}",
                    "Следующий коктейль →"
                    if i + 1 < len(deck)
                    else "Повторить с начала",
                )
            )
            if active == "recall":
                views[active] = f"🎓 {i + 1} из {len(deck)}\n\n" + views[active]
    edit = bool(tab)
    reference = ""
    if row["section"] == "classic":
        if active == "recipe":
            buttons.extend(specials.related(row["title"]))
        # Reveal the serving only after the trainee has tried to recall it.
        if active == "recall":
            edit = False
        elif not tab or s.get("recalling"):
            reference = await send_reference(ui.m, row)
            edit = False
        else:
            reference = s.get("reference", "")

    buttons.extend([("page:" + str(s["page"]), "К списку"), MENU])
    await ui.show(
        views[active] + reference,
        buttons,
        edit=edit,
        recalling=active == "recall",
        reference=reference,
        photo=photo,
        parse_mode="HTML",
        section=s["section"],
        page=s["page"],
        query=s["query"],
        style=s.get("style", ""),
    )


async def card(ui, key, reveal=False, tab=None):
    with database() as db:
        rows = db.execute("SELECT * FROM cards ORDER BY id<0 DESC,abs(id)").fetchall()
    row = next((r for r in rows if str(r["id"]) == key), None)
    if not row:
        return await ui.home("Список обновился.\n")
    if (
        row["id"] < 0
        and row["section"] == "walls"
        and (walls.entry(row) or row["title"] in walls.GUIDES)
    ):
        return await walls.show(ui, row, rows, tab)
    if row["id"] < 0 and row["section"] in ("classic", "stories", "author", "soft"):
        return await cocktail(ui, row, rows, tab)
    s = ui.state
    buttons = []
    text = row["title"]
    if row["section"] == "quiz" and not reveal:
        buttons.append(("answer:" + key, "Показать материал для сверки"))
    else:
        text += "\n\n" + row["body"]
        if row["section"] == "quiz":
            ids = [r["id"] for r in rows if r["section"] == "quiz"]
            i = ids.index(row["id"])
            if i + 1 < len(ids):
                buttons.append((f"card:{ids[i + 1]}", "Следующий вопрос →"))
    if row["photo"]:
        await ui.m.answer_photo(row["photo"])
    if ui.admin and row["id"] > 0:
        buttons.append(("remove:" + key, "Удалить свою карточку"))
    await ui.show(
        text,
        buttons + [("page:" + str(s["page"]), "К списку"), MENU],
        section=s["section"],
        page=s["page"],
        query=s["query"],
        style=s.get("style", ""),
    )


async def route(ui, action, text):
    ui.panel = False
    s = ui.state
    m = ui.m
    if text == specials.BUTTON:
        return await specials.issue_list(ui, 0)
    if action and action.startswith("bs:"):
        return await specials.route(ui, action)
    if action and action.startswith("guide:"):
        return await kef_guide.route(ui, action)
    if text in START:
        key = START[text]
        if key in LISTS:
            return await checklist(ui, key)
        return await browse(ui, key)
    if (
        text in ("/menu", "/cancel", "/back", BTN_BACK)
        or text.split("@")[0].split(" ")[0] == "/start"
    ):
        return await ui.home()
    if action:
        op, *args = action.split(":")
        if op == "tick":
            return await checklist(ui, *args)
        if op == "new":
            return await ui.show(
                "Снять все ваши отметки в этом списке?",
                [
                    ("tick:" + args[0] + ":reset", "Да, начать заново"),
                    ("resume:" + args[0], "Отмена"),
                ],
            )
        if op == "resume":
            return await checklist(ui, *args)
        if op == "browse":
            return await browse(ui, *args)
        if op == "families":
            return await families(ui)
        if op == "family":
            return await browse(ui, s["section"], style=s["styles"][int(args[0])])
        if op == "tab":
            return await card(ui, args[0], tab=args[1])
        if op == "next":
            return await card(ui, args[0], tab="recall")
        if op == "page":
            return await browse(
                ui, s["section"], int(args[0]), s["query"], s.get("style", "")
            )
        if op in ("card", "answer"):
            return await card(ui, args[0], op == "answer")
        if ui.admin:
            if op == "write":
                return await ui.show(
                    "Первая строка — заголовок, остальные — текст. Можно прислать фото с подписью в таком же формате.",
                    [MENU],
                    write=args[0],
                )
            if op == "remove":
                return await ui.show(
                    "Удалить карточку из КЭП?", [("delete:" + args[0], "Удалить"), MENU]
                )
            if op == "delete":
                with database() as db:
                    db.execute("DELETE FROM cards WHERE id=? AND id>0", args)
                return await ui.home("Карточка удалена.\n")
            if op == "import":
                from aiogram.types import Document

                try:
                    rows = await read_pack(m.bot, Document(**s["doc"]))
                except (
                    ValueError,
                    TypeError,
                    KeyError,
                    AttributeError,
                    TelegramAPIError,
                ):
                    return await ui.home(
                        "Не удалось загрузить файл. Отправьте ещё раз.\n"
                    )
                replace_pack(rows)
                return await ui.home(f"✅ Загружено карточек · {len(rows)}\n")
        return await ui.home()
    if ui.admin and m.document:
        if (m.document.file_name or "").lower().endswith(".xlsx"):
            if (m.document.file_size or 0) > MANUAL_LIMIT:
                return await ui.show(
                    "Для спешлов нужен мануал XLSX до 3 МБ.", [specials.HOME, MENU]
                )
            return await specials.load_file(ui, m.document.file_id)
        try:
            rows = await read_pack(m.bot, m.document)
        except (ValueError, TypeError, KeyError, AttributeError, TelegramAPIError):
            return await ui.home(
                "Не удалось прочитать пакет КЭП. Данные не изменены.\n"
            )
        return await ui.show(
            f"Загрузить {len(rows)} карточек в КЭП? Они заменят предыдущий пакет. Добавленные вручную карточки сохранятся.",
            [("import", "Загрузить в КЭП"), MENU],
            doc=m.document.model_dump(mode="json"),
        )
    if "guide" in s and text and not text.startswith("/"):
        if len(text) > 100:
            return await m.answer("Сократите запрос до 100 символов.")
        return await kef_guide.listing(ui, s["guide"], query=text)
    if "plan" in s and text:
        return await specials.calculate(ui, text)
    if ui.admin and "write" in s:
        title, _, body = (text or m.caption or "").partition("\n")
        if not 1 <= len(title.strip()) <= 200 or not 1 <= len(body.strip()) <= 3500:
            return await m.answer(
                "Нужны заголовок до 200 символов и текст до 3500 с новой строки."
            )
        with database() as db:
            db.execute(
                "INSERT INTO cards(section,title,body,photo) VALUES(?,?,?,?)",
                (
                    s["write"],
                    title.strip(),
                    body.strip(),
                    m.photo[-1].file_id if m.photo else None,
                ),
            )
        return await browse(ui, s["write"])
    if "section" in s and text and not text.startswith("/") and len(text) <= 100:
        return await browse(ui, GROUP.get(s["section"], s["section"]), query=text)
    return await ui.home()

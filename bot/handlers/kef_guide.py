"""Training material for КЭФ. Only routed from the private КЭП venue."""

import json
import re
import unicodedata
from contextlib import suppress
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from aiogram.exceptions import TelegramAPIError
from aiogram.types import FSInputFile

from bot.handlers.kitchen import MENUS
from bot.handlers.venues import MENU, PAGE

ROOT = Path(__file__).resolve().parents[1] / "kef"


def load(name):
    return json.loads((ROOT / f"{name}.json").read_text(encoding="utf-8"))


PLACES = load("places")
CATALOGS = {
    "tour": [p for p in PLACES if p["group"] == "Концепция и экскурсия"],
    "rooms": [p for p in PLACES if p["group"] == "Залы"],
    "wine": load("wines"),
    "shop": load("products"),
}
TITLES = {
    "tour": "🎸 Концепция и экскурсия",
    "rooms": "🇮🇹 Залы КЭФ",
    "wine": "🍷 Винная карта",
    "shop": "🛍 Витрина",
}
ENTRIES = [(f"guide:{k}", v) for k, v in TITLES.items()]
TRAINING = ("browse:train", "🎓 К обучению")
HOME = [TRAINING, MENU]
TABS = {
    "wine": ["📜 Вся карточка", "📖 История", "🥂 Подача", "💬 Гостю", "🍷 Кратко"],
    "shop": ["🛍 Товар", "💬 Как предложить"],
    "tour": ["🎸 Остановка", "📖 Подробнее", "💬 Гостю"],
    "rooms": ["🇮🇹 Зал", "📖 История места", "💬 Гостю"],
}
HINTS = {
    "wine": "Выберите раздел или напишите название, сорт, регион или блюдо. Например, «ризотто».\n\n"
    "Сначала откроется полная карточка. Для быстрой подсказки за стойкой нажмите «Кратко». Данные об урожаях относятся к указанным образцам. Вкус и температура — ориентиры для обучения. Перед заказом сверьте этикетку, год, цену и объём подачи.",
    "shop": "Выберите полку или напишите название товара. Например, «трюфель».\n\n"
    "На карточке указана розничная цена. Перед продажей проверьте наличие и ценник. При аллергии сверьте полный состав и следы на упаковке.",
    "tour": "Пройдите от рояля к бару. Выберите одну деталь для гостя и расскажите о ней своими словами.",
    "rooms": "В анфиладе три зала. Узнайте, какое место в Италии дало каждому залу имя. На вкладке «Гостю» — короткая история для разговора у стола.",
}


def normalize(s):
    s = unicodedata.normalize("NFD", s.lower())
    return re.findall(
        r"[а-яa-z0-9]+", "".join(c for c in s if not unicodedata.combining(c))
    )


def parts(kind, d):
    fields = [
        d.get(k, "")
        for k in ("title", "label", "group", "grapes", "region", "size", "style")
    ]
    if kind == "wine":
        fields.extend(
            [
                d["nose"],
                d["taste"],
                MENUS["k"][d["dish"]]["title"],
                d["estate"],
                d["house"],
                d["bottle"],
            ]
        )
        if "0%" in d["title"]:
            fields.append("безалкогольное без алкоголя")
    elif kind == "shop":
        fields.append(d["story"])
    else:
        fields.extend([d["intro"], d["story"]])
    return " ".join(normalize(" ".join(fields)))


def groups(kind):
    return list(dict.fromkeys(d["group"] for d in CATALOGS[kind]))


def select(kind, group=None, query=""):
    terms = normalize(query)
    if query and not terms:
        return []
    matches = []
    for i, d in enumerate(CATALOGS[kind]):
        if group is not None and d["group"] != group:
            continue
        if terms:
            index = parts(kind, d)
            if not all(t in index for t in terms):
                continue
        matches.append(i)
    return matches


def cost(d):
    if d["price"] is None:
        return "Уточнить цену"
    return f"{d['price']:,} ₽".replace(",", " ")


def offer(d):
    return " · ".join(filter(None, (d.get("size"), cost(d))))


def references(urls):
    links = []
    for i, url in enumerate(urls):
        label = "Источник" if not i else "Подробнее"
        links.append(f'<a href="{escape(url)}">{label}</a>')
    return " · ".join(links)


def quote(text):
    return f"<blockquote>{escape(text)}</blockquote>"


def wine_history(d):
    title = escape(d.get("history_title", "История дома"))
    blocks = [
        f"<b>{title} · {escape(d['estate'])}</b>\n{escape(d['house'])}",
        f"<b>История бутылки</b>\n{escape(d['bottle'])}",
    ]
    if "details" in d:
        blocks.append("<b>Виноделие и детали выпуска</b>\n" + escape(d["details"]))
    return "\n\n".join(blocks)


def wine_sources(d):
    links = []
    if d.get("photo", "").startswith("archive"):
        links.append("Архив КЭФ")
    urls = ([d["url"]] if "url" in d else []) + d.get("reading", [])
    for url in urls:
        site = urlsplit(url).netloc.removeprefix("www.")
        if url.lower().endswith(".pdf"):
            site += " · PDF"
        links.append(f'<a href="{escape(url)}">{escape(site)}</a>')
    return "<i>Источники</i> · " + " · ".join(links)


def wine_body(d, tab):
    dish = escape(MENUS["k"][d["dish"]]["title"])
    style = f"{escape(d['style'])} · " if "style" in d else ""
    identity = (
        f"<i>{escape(d['label'])}</i>\n{style}{escape(d['region'])}\n"
        f"<b>Сорта по карте</b> · {escape(d['grapes'])}"
    )
    tasting = (
        f"<b>Глаз</b> · {escape(d['eye'])}\n"
        f"<b>Нос</b> · {escape(d['nose'])}\n"
        f"<b>Рот</b> · {escape(d['taste'])}"
    )
    pairing = f"<b>Подача</b> · {d['temp']} °C\n<b>Кухня КЭФ</b> · {dish}\n{escape(d['pitch'])}"
    if "food" in d:
        pairing += "\n<b>Другие сочетания</b> · " + escape(d["food"])
    guest = "<b>Как рассказать гостю</b>\n" + quote(d["guest"])
    if tab == 0:
        return "\n\n".join(
            (identity, wine_history(d), tasting, pairing, guest, wine_sources(d))
        )
    if tab == 1:
        return f"{wine_history(d)}\n\n{wine_sources(d)}"
    if tab == 2:
        service = "Перед открытием покажите этикетку, согласуйте год и цену."
        if d["group"] in ("По бокалам", "Херес и порто"):
            service = "Уточните объём налива и цену по текущей карте."
        return f"{pairing}\n\n<i>{service}</i>"
    if tab == 3:
        return f"{guest}\n\n<b>К столу · {dish}</b>\n{quote(d['pitch'])}\n\n<b>Если спросят о вкусе</b>\n{escape(d['nose'])}. {escape(d['taste'])}."
    return f"{identity}\n\n{tasting}\n\n<b>Подача</b> · {d['temp']} °C\n<b>Кухня КЭФ</b> · {dish}"


async def send_bottle(message, d, photo):
    """Keep the full card accessible even if Telegram rejects the image."""
    caption = f"<b>{escape(d['title'])}</b>\n<i>Фото для ориентира. Год, объём и оформление могут отличаться.</i>"
    if "image_source" in d:
        caption += f'\n<a href="{escape(d["url"])}">Источник фото</a>'
    with suppress(TelegramAPIError, OSError):
        await message.answer_photo(photo, caption=caption, parse_mode="HTML")


def question(kind, d):
    if kind == "wine":
        return "Расскажите за полминуты, кто сделал это вино и чем запоминается бутылка. Затем назовите сорт, два аромата, температуру и блюдо из нашей кухни."
    if kind == "shop":
        return "Как описать вкус, что посоветовать приготовить и сколько стоит товар?"
    return d["question"]


def render(kind, d, tab):
    head = f"<b>{escape(d['title'])}</b>"
    if tab == "quiz":
        return f"🎙 {head}\n\n{quote(question(kind, d))}\n\n<i>Ответьте вслух и проверьте себя.</i>"
    if kind in ("wine", "shop"):
        head += f"\n<i>{d['group']} · {offer(d)}</i>"
    if kind == "wine":
        body = wine_body(d, tab)
    elif kind == "shop":
        if tab == 0:
            body = (f"<b>{escape(d['region'])}</b>\n" if d["region"] else "") + escape(
                d["story"]
            )
        else:
            body = f"<b>Как предложить</b>\n{quote(d['pitch'])}\n\n<b>Идея для дома</b>\n{escape(d['use'])}"
    elif tab == 0:
        body = f"<i>{escape(d['subtitle'])}</i>\n\n{escape(d['intro'])}"
    elif tab == 1:
        body = escape(d["story"])
        if d["urls"]:
            body += "\n\n" + references(d["urls"])
    elif tab == 2:
        body = f"<b>Рассказ гостю</b>\n{quote(d['pitch'])}"
    else:
        body = f"{quote(d['question'])}\n\n<b>Пример ответа</b>\n{escape(d['reply'])}"
    return head + "\n\n" + body


def search_buttons(query):
    buttons = []
    for kind, label in TITLES.items():
        matches = select(kind, query=query)
        if matches:
            buttons.append((f"guide:find:{kind}", f"{label} · {len(matches)}"))
    return buttons


async def home(ui, kind):
    if kind in ("tour", "rooms"):
        return await listing(ui, kind)
    buttons = [
        (f"guide:group:{i}", f"{g} · {len(select(kind, g))}")
        for i, g in enumerate(groups(kind))
    ]
    return await ui.show(
        f"<b>{TITLES[kind]} · {len(CATALOGS[kind])}</b>\n\n{HINTS[kind]}",
        buttons + HOME,
        parse_mode="HTML",
        guide=kind,
    )


async def listing(ui, kind, group=None, query="", page=0):
    ids = select(kind, group, query)
    title = f"<b>{TITLES[kind]}</b>\n\n"
    if query:
        title += f"Поиск · {escape(query)}\nНайдено · {len(ids)}"
        if not ids:
            title += "\nПопробуйте другое слово или выберите раздел."
    elif group:
        title += f"{group} · {len(ids)}"
    else:
        title += HINTS[kind]
    buttons = []
    for i in ids[page : page + PAGE]:
        d = CATALOGS[kind][i]
        label = d["title"]
        if "price" in d:
            label = f"{offer(d)} · {label}"
        buttons.append((f"guide:show:{i}", label))
    if page:
        buttons.append((f"guide:page:{page - PAGE}", "← Назад"))
    if page + PAGE < len(ids):
        buttons.append((f"guide:page:{page + PAGE}", "Дальше →"))
    if group or query:
        buttons.append((f"guide:{kind}", TITLES[kind]))
    if kind == "tour":
        buttons.append(("guide:rooms", TITLES["rooms"]))
    if kind == "rooms":
        buttons.append(("guide:tour", TITLES["tour"]))
    await ui.show(
        title,
        buttons + HOME,
        parse_mode="HTML",
        guide=kind,
        criteria={"group": group, "query": query},
    )


async def show(ui, kind, index, tab=0, edit=False):
    criteria = ui.state["criteria"]
    ids = select(kind, **criteria)
    pos = ids.index(index)
    d = CATALOGS[kind][index]
    text = render(kind, d, tab)
    photo = (
        FSInputFile(ROOT / "photos" / d["photo"])
        if "photo" in d and tab != "quiz"
        else None
    )
    if kind == "wine" and photo:
        if not edit:
            await send_bottle(ui.m, d, photo)
        photo = None
    if tab == "quiz":
        answer = {"wine": 0, "shop": 1}.get(kind, 3)
        buttons = [(f"guide:tab:{index}:{answer}", "✅ Проверить себя")]
    else:
        buttons = [
            (f"guide:tab:{index}:{n}", label)
            for n, label in enumerate(TABS[kind])
            if n != tab
        ]
        buttons.append((f"guide:tab:{index}:quiz", "🎙 Самопроверка"))
    if pos + 1 < len(ids):
        buttons.append((f"guide:show:{ids[pos + 1]}", "Дальше →"))
    buttons.append((f"guide:page:{pos // PAGE * PAGE}", "← К списку"))
    if any(criteria.values()):
        buttons.append((f"guide:{kind}", TITLES[kind]))
    await ui.show(
        text,
        buttons + HOME,
        parse_mode="HTML",
        photo=photo,
        edit=edit and bool(photo) == bool(ui.m.photo),
        disable_preview=kind == "wine",
        guide=kind,
        criteria=criteria,
    )


async def route(ui, action):
    _, op, *args = action.split(":")
    if op == "find":
        return await listing(ui, args[0], query=ui.state["query"])
    if op in CATALOGS:
        return await home(ui, op)
    kind = ui.state["guide"]
    if op == "group":
        return await listing(ui, kind, groups(kind)[int(args[0])])
    if op == "page":
        return await listing(ui, kind, page=int(args[0]), **ui.state["criteria"])
    if op == "show":
        return await show(ui, kind, int(args[0]))
    if op == "tab":
        tab = "quiz" if args[1] == "quiz" else int(args[1])
        return await show(ui, kind, int(args[0]), tab, edit=True)

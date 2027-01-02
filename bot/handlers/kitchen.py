"""Private, venue-scoped food handbook and service practice."""

import json
import random
import re
from html import escape
from pathlib import Path

from aiogram.types import FSInputFile

from bot.handlers.venues import MENU, PAGE
from bot.venues import BARS

ROOT = Path(__file__).resolve().parents[1] / "kitchen"
MENUS = {
    bar: json.loads((ROOT / f"{bar}.json").read_text(encoding="utf-8")) for bar in BARS
}
CASES = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
CATALOG = ("food:catalog", "🍽 Кухня")
TRAINING = ("food:train", "🎓 Обучение по кухне")
SEARCH = ("food:search", "🔎 Найти блюдо или напиток")
BACK = ("food:library", "📚 В библиотеку")
TABS = {
    "story": "🍽 Блюдо",
    "sale": "💬 Как предложить",
    "pair": "🥂 Пейринги",
    "check": "⚠️ Состав",
}
SAFETY = "При аллергии передайте запрос кухне. Сверьте соусы, заготовки и риск перекрёстного контакта. По этой карточке нельзя гарантировать безопасность."


def groups(bar):
    return list(dict.fromkeys(d["group"] for d in MENUS[bar].values()))


def words(text):
    return re.findall(r"[а-яa-z0-9]+", text.lower().replace("ё", "е"))


def select(bar, group=None, query=""):
    result = []
    terms = words(query)
    # Match common Russian case endings, e.g. «говядина» / «говядины».
    terms = [t[:-1] if len(t) >= 5 and t[-1] in "аыияуео" else t for t in terms]
    for code, d in MENUS[bar].items():
        if group is not None and d["group"] != group:
            continue
        if query:
            haystack = " ".join(
                words(
                    " ".join(
                        [
                            d["title"],
                            d["group"],
                            d["ingredients"],
                            d["pair"][0],
                            d["zero"][0],
                        ]
                    )
                )
            )
            if not terms or not all(t in haystack for t in terms):
                continue
        result.append(code)
    return result


def card_text(d, view):
    weight = f" · {d['grams']} г" if "grams" in d else ""
    head = f"<b>{escape(d['title'])}</b>\n<i>{escape(d['group'])}{weight}</i>"
    if view == "reply":
        body = (
            f"<b>Вопрос гостя</b>\n{escape(d['request'])}\n\n"
            f"<b>Пример ответа</b>\n<blockquote>{escape(d['reply'])}</blockquote>\n\n"
            f"<b>Перед заказом</b>\n{escape(d['check'])}\n\n"
            "<i>Сверьте свой выбор напитков в пейрингах.</i>"
        )
    elif view == "story":
        body = (
            escape(d["story"])
            + "\n\n<b>Гостю за 15 секунд</b>\n"
            + f"<blockquote>{escape(d['pitch'])}</blockquote>"
        )
    elif view == "check":
        body = (
            f"<b>Что входит</b>\n{escape(d['ingredients'])}\n\n"
            f"<b>Что уточнить до заказа</b>\n{escape(d['check'])}\n\n<i>{SAFETY}</i>"
        )
    elif view == "pair":
        body = "\n\n".join(
            f"<b>{label}</b>\n{escape(d[key][0])}\n{escape(d[key][1])}"
            for key, label in (("pair", "С алкоголем"), ("zero", "Без алкоголя"))
        )
        body += "\n\n<i>Это рекомендации. Сверьте наличие и ограничения гостя. Безалкогольная пара относится только к напитку.</i>"
    else:
        body = (
            f"<b>Спросите</b>\n<blockquote>{escape(d['ask'])}</blockquote>\n\n"
            f"<b>Если попали во вкус</b>\n<blockquote>{escape(d['pitch'])}</blockquote>\n\n"
            f"<b>{escape(d['follow'][0])}</b>\n<blockquote>{escape(d['follow'][1])}</blockquote>"
        )
    return head + "\n\n" + body


async def catalog(ui, practice=False):
    bar = ui.bar
    title = "🎙 Тренировка по блюдам" if practice else "🍽 Кухня"
    header = f"<b>{title} · {BARS[bar]}</b>\n<i>{len(MENUS[bar])} блюд</i>\n\n"
    if practice:
        header += (
            "Выберите тему. Попробуйте принять заказ вслух, затем откройте подсказки."
        )
    else:
        header += (
            "Выберите раздел или найдите блюдо по названию, ингредиенту или напитку."
        )
    buttons = [
        (f"food:group:{i}", f"{group} · {len(select(bar, group))}")
        for i, group in enumerate(groups(bar))
    ]
    if not practice:
        buttons.insert(0, SEARCH)
    await ui.show(
        header, buttons + [TRAINING, BACK, MENU], parse_mode="HTML", practice=practice
    )


async def listing(ui, group=None, query="", page=0, practice=False):
    ids = select(ui.bar, group, query)
    if not ids:
        return await ui.show(
            "Ничего не нашёл. Напишите короче, например «сыр» или «стейк».",
            [CATALOG, MENU],
            food_search=True,
        )
    buttons = [
        (f"food:open:{code}", MENUS[ui.bar][code]["title"])
        for code in ids[page : page + PAGE]
    ]
    if page:
        buttons.append((f"food:page:{page - PAGE}", "← Назад"))
    if page + PAGE < len(ids):
        buttons.append((f"food:page:{page + PAGE}", "Дальше →"))
    if query:
        buttons.append(SEARCH)
    heading = escape(group) if group else "Поиск · " + escape(query)
    title = "🎙 Вспомните блюдо" if practice else "🍽 Кухня"
    text = f"{title} · {BARS[ui.bar]}\n<b>{heading}</b>\n\nНайдено · {len(ids)}"
    back = ("food:practice", "К темам тренировки") if practice else CATALOG
    await ui.show(
        text,
        buttons + [back, MENU],
        parse_mode="HTML",
        food_list={"group": group, "query": query, "page": page, "practice": practice},
    )


async def dish(ui, code, view=None):
    context = ui.state["food_list"].copy()
    ids = select(ui.bar, context["group"], context["query"])
    if code not in ids:
        return await catalog(ui)
    i = ids.index(code)
    context["page"] = (i // PAGE) * PAGE
    d = MENUS[ui.bar][code]
    buttons = []
    photo = None
    if context["practice"] and not view:
        text = (
            f"🎙 <b>У стола · {i + 1} из {len(ids)}</b>\n\n<b>{escape(d['title'])}</b>\n\n"
            f"<blockquote>{escape(d['request'])}</blockquote>\n\n"
            "Ответьте вслух. Что важно уточнить? Как описать вкус и состав? "
            "Если блюдо не подходит, объясните почему.\n\n"
            "Выберите напиток и безалкогольную пару. Объясните свой выбор."
        )
        buttons.append((f"food:tab:{code}:reply", "Проверить себя"))
    else:
        active = view or "story"
        text = card_text(d, active)
        buttons.extend(
            (f"food:tab:{code}:{key}", label)
            for key, label in TABS.items()
            if key != active
        )
        if context["practice"] and active != "reply":
            buttons.append((f"food:tab:{code}:reply", "🎙 Пример ответа"))
        if "photo" in d:
            photo = FSInputFile(ROOT / "photos" / d["photo"])
    if i + 1 < len(ids):
        buttons.append(("food:open:" + ids[i + 1], "Следующее блюдо →"))
    elif context["practice"]:
        buttons.append(("food:practice", "Выбрать другую тему"))
    buttons.extend([("food:page:" + str(context["page"]), "К списку"), TRAINING, MENU])
    edit = bool(view and bool(photo) == bool(ui.m.photo))
    await ui.show(
        text, buttons, parse_mode="HTML", photo=photo, edit=edit, food_list=context
    )


async def training(ui):
    text = (
        f"🎓 <b>Обучение · Кухня · {BARS[ui.bar]}</b>\n\n"
        "<b>1. Разговор с гостем</b>\nКак уточнить запрос, предложить блюдо и объяснить пару.\n\n"
        "<b>2. Практика по меню</b>\nВыберите раздел, ответьте вслух и сверьтесь с карточкой.\n\n"
        "<b>3. Заказы у стойки</b>\nДесять ситуаций с разбором и повтором ошибок."
    )
    await ui.show(
        text,
        [
            ("food:lesson", "💬 Как вести разговор"),
            ("food:practice", "🎙 Тренировка по блюдам"),
            ("food:quiz", "📝 Проверка · 10 ситуаций"),
            CATALOG,
            BACK,
            MENU,
        ],
        parse_mode="HTML",
    )


async def lesson(ui):
    if ui.bar == "k":
        example = (
            "Вам ближе прохладный салат с лаймом или что-то тёплое и сливочное?",
            "Тогда предложу орзо. Это мелкая паста, похожая на рис. В сливочном соусе и креветки, и мясо камчатского краба.",
            "К орзо я бы взял French 75. Лимон подчёркивает сладость краба, а пузырьки освежают после сливок. Без алкоголя могу предложить лимонад «Сицилия».",
            "Напомните о белом вине в самом блюде, если гость исключает алкоголь.",
        )
    else:
        example = (
            "Какой стейк вам больше нравится, с тонкими прожилками жира или постный и мягкий?",
            "Для сочности предложу рибай. У него жир распределён по всему куску и подтаивает на гриле. Какую прожарку вы любите?",
            "Если хочется красного, советую каберне Eugenio Bustos. У него хватит терпкости для рибая. Из безалкогольного есть Datsch с лёгкой хмелевой горчинкой.",
            "Согласуйте вес, цену и прожарку. Предложите битые огурцы, если хочется добавить к мясу что-то кислое и хрустящее.",
        )
    blocks = [f"💬 <b>Разговор с гостем · {BARS[ui.bar]}</b>"]
    for title, line in zip(
        [
            "Выясните, чего хочется",
            "Свяжите выбор со вкусом",
            "Спросите про напитки и объясните пару",
        ],
        example,
    ):
        blocks.append(f"<b>{title}</b>\n<blockquote>{line}</blockquote>")
    blocks.extend(
        [
            "<b>Перед отправкой заказа</b>\n" + example[3],
            "<b>Если гость отказался</b>\n«Хорошо, оставим только блюдо». Дайте человеку спокойно сделать выбор.",
            "<b>Если гость сообщил об аллергии</b>\n" + SAFETY,
        ]
    )
    await ui.show(
        "\n\n".join(blocks),
        [("food:practice", "🎙 Попробовать самому"), TRAINING, MENU],
        parse_mode="HTML",
    )


async def quiz(ui, deck, missed, total):
    if not deck:
        buttons = [("food:retry", "↻ Повторить ошибки")] if missed else []
        return await ui.show(
            f"<b>Результат · {total - len(missed)} из {total}</b>\n\n"
            + (
                "Разберите ещё раз ситуации, в которых ошиблись."
                if missed
                else "Все ответы верны. Попробуйте теперь принять заказ вслух."
            ),
            buttons + [("food:quiz", "Пройти заново"), TRAINING, MENU],
            parse_mode="HTML",
            missed=missed,
        )
    case = CASES[ui.bar][deck[0]]
    options = [case["answer"], *case["others"]]
    order = random.sample(range(len(options)), len(options))
    buttons = [(f"food:answer:{idx}", options[idx]) for idx in order]
    await ui.show(
        f"<b>Заказ {total - len(deck) + 1} из {total} · {BARS[ui.bar]}</b>\n\n<blockquote>{escape(case['question'])}</blockquote>",
        buttons + [TRAINING],
        parse_mode="HTML",
        deck=deck,
        missed=missed,
        total=total,
    )


async def route(ui, action):
    ui.panel = False
    _, op, *args = action.split(":")
    s = ui.state
    if op in ("catalog", "practice"):
        return await catalog(ui, op == "practice")
    if op == "train":
        return await training(ui)
    if op == "lesson":
        return await lesson(ui)
    if op == "library":
        if ui.bar == "k":
            from bot.handlers.kep import browse

            return await browse(ui, "lib")
        from bot.handlers.library import send_library_home
        from bot.venues import remember

        remember(ui.uid, ui.bar, {})
        return await send_library_home(ui.m)
    if op == "search":
        return await ui.show(
            "Напишите название блюда, ингредиент или напиток. Например, «говядина».",
            [CATALOG, MENU],
            food_search=True,
        )
    if op == "group":
        return await listing(
            ui, group=groups(ui.bar)[int(args[0])], practice=s["practice"]
        )
    if op == "page":
        return await listing(ui, **{**s["food_list"], "page": int(args[0])})
    if op in ("open", "tab"):
        return await dish(ui, *args)
    if op in ("quiz", "retry"):
        pool = s["missed"] if op == "retry" else range(len(CASES[ui.bar]))
        return await quiz(ui, random.sample(pool, len(pool)), [], len(pool))
    if op == "answer":
        index, *deck = s["deck"]
        case = CASES[ui.bar][index]
        correct = args[0] == "0"
        missed = s["missed"] + ([] if correct else [index])
        text = (
            "<b>Верно</b>" if correct else "<b>Разберём ответ</b>"
        ) + f"\n{escape(case['answer'])}\n\n{escape(case['why'])}"
        return await ui.show(
            text,
            [("food:next", "Следующий заказ →" if deck else "Мой результат"), TRAINING],
            edit=True,
            parse_mode="HTML",
            deck=deck,
            missed=missed,
            total=s["total"],
        )
    if op == "next":
        return await quiz(ui, s["deck"], s["missed"], s["total"])

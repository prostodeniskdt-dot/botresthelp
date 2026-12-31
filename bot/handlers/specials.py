"""КЭП only. The weekly set and the regular cocktail cards have separate recipes."""

import asyncio
import json
import logging
from decimal import Decimal
from html import escape
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile

from aiogram.exceptions import TelegramAPIError

from bot.handlers.venues import MENU, PAGE
from bot.specials import read_manual
from bot.venues import database

BUTTON = "💿 Спешлы недели"
HOME = ("bs:home", BUTTON)
ARCHIVE = ("bs:list:0", "📚 Все выпуски")
UPLOAD = ("bs:upload", "➕ Загрузить выпуск")
SEED = {
    v["number"]: v
    for v in json.loads(
        (Path(__file__).resolve().parents[1] / "kep_specials.json").read_text(
            encoding="utf-8"
        )
    )
}
DEFAULT = 4
TOPICS = {
    "context": "🎙 История выпуска",
    "speech": "💬 Как рассказать гостю",
    "shift": "🍽 Смена и аллергены",
}
VIEWS = {
    "mini": "🍸 Мини-порция",
    "full": "📋 Полная порция",
    "story": "📖 История и вкус",
    "details": "🔎 Детали и проработка",
}
logger = logging.getLogger(__name__)


def catalog():
    issues = SEED.copy()
    with database() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS bside(number INTEGER PRIMARY KEY, content TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS bside_current(id INTEGER PRIMARY KEY, number INTEGER, revision INTEGER)"
        )
        db.execute("INSERT OR IGNORE INTO bside_current VALUES(1,?,0)", (DEFAULT,))
        current, revision = db.execute(
            "SELECT number,revision FROM bside_current WHERE id=1"
        ).fetchone()
        for number, record in db.execute("SELECT number,content FROM bside"):
            issues[number] = json.loads(record)
    return issues, current, revision


def publish(number, revision, draft=None):
    with database() as db:
        if not db.execute(
            "UPDATE bside_current SET number=?,revision=revision+1 WHERE id=1 AND revision=?",
            (number, revision),
        ).rowcount:
            return False
        if draft:
            db.execute(
                "INSERT OR REPLACE INTO bside VALUES(?,?)",
                (number, json.dumps(draft, ensure_ascii=False)),
            )
    return True


def title(issue):
    return f"Vol. {issue['number']:02d} · {issue['title']}"


def related(name):
    issues, current, _ = catalog()
    for n in sorted(issues, key=lambda x: (x == current, x), reverse=True):
        for index, drink in enumerate(issues[n]["drinks"]):
            if drink["name"].casefold() == name.casefold():
                label = "Спешл недели" if n == current else "Архив"
                return [(f"bs:mini:{n}:{index}", f"💿 {label} · мини · Vol. {n:02d}")]
    return []


def search(query, normalize):
    issues, current, _ = catalog()
    result = []
    q = normalize(query)
    if not q:
        return []
    for n in sorted(issues, key=lambda x: (x == current, x), reverse=True):
        issue = issues[n]
        if q in normalize(title(issue)):
            result.append((f"bs:set:{n}", f"💿 {title(issue)}"))
        for i, d in enumerate(issue["drinks"]):
            if q in normalize(d["name"]):
                result.append((f"bs:mini:{n}:{i}", f"🍸 {d['name']} · сет {n:02d}"))
    return result[:5]


def pages(blocks, limit=1800):
    result = []
    for block in blocks:
        if not result or len(result[-1]) + len(block) + 2 > limit:
            result.append(block)
        else:
            result[-1] += "\n\n" + block
    return result


def fields(pairs):
    return [f"<b>{escape(label)}</b>\n{escape(value)}" for label, value in pairs]


def formula(drink, full=False):
    items = drink["formula"]
    col = 1 if full else 2
    lines = [
        f"• {escape(r[0])}  ·  <b>{escape(r[col])} {escape(r[3])}</b>"
        for r in items[:-1]
    ]
    total = items[-1]
    lines.append(
        f"\nЖидкая закладка  ·  <b>{escape(total[col])} {escape(total[3])}</b>"
    )
    if total[4]:
        lines.append("<i>" + escape(total[4]) + "</i>")
    return "\n".join(lines)


def shopping(issue, count):
    blocks = []
    for d in issue["drinks"]:
        lines = [f"<b>{escape(d['name'])}</b>"]
        for item, _, mini, unit, _ in d["formula"][:-1]:
            value = format(
                (Decimal(mini.replace(",", ".")) * count).normalize(), "f"
            ).replace(".", ",")
            lines.append(f"• {escape(item)}  ·  <b>{value} {escape(unit)}</b>")
        blocks.append("\n".join(lines))
    return blocks


async def show_set(ui, number=None, notice=""):
    issues, current, revision = catalog()
    issue = issues[current if number is None else number]
    n = issue["number"]
    label = "Спешл недели" if n == current else "Архив"
    header = f"{notice}💿 <b>{escape(title(issue))}</b>\nThe B-Side Sessions · {label}"
    lineup = "  →  ".join(escape(d["name"]) for d in issue["drinks"])
    overview = pages(
        [header, "<b>Порядок подачи</b>\n" + lineup, *fields(issue["context"])],
        limit=4000,
    )
    buttons = [
        (f"bs:{k}:{n}", v) for k, v in TOPICS.items() if k != "context" and issue[k]
    ]
    buttons.extend(
        (f"bs:mini:{n}:{i}", f"🍸 {i + 1:02d} · {d['name']} · ТТК")
        for i, d in enumerate(issue["drinks"])
    )
    buttons += [(f"bs:plan:{n}", "🧮 Рассчитать на смену"), ARCHIVE]
    if n != current and ui.admin:
        buttons.append((f"bs:activate:{n}", "Сделать спешлом недели"))
    if ui.admin:
        buttons.append(UPLOAD)
    for part in overview[:-1]:
        await ui.m.answer(part, parse_mode="HTML")
    await ui.show(
        overview[-1],
        buttons + [MENU],
        parse_mode="HTML",
        revision=revision,
    )


async def issue_list(ui, page, choices=None, file=None):
    if choices is None:
        issues, current, _ = catalog()
        options = [
            (f"bs:set:{n}", title(issues[n]))
            for n in sorted(issues, key=lambda x: (x == current, x), reverse=True)
        ]
        text = (
            f"💿 The B-Side Sessions\nНа этой неделе — {issues[current]['title']}.\n\n"
            "Выберите спешл, чтобы узнать историю сета и порядок подачи."
        )
        key = "list"
    else:
        options = [
            (f"bs:preview:{n}", f"Vol. {int(n):02d} · {choices[n]}")
            for n in sorted(choices, key=int, reverse=True)
        ]
        text = "Какой выпуск загрузить из мануала?"
        key = "choose"
    buttons = options[page : page + PAGE]
    if page:
        buttons.append((f"bs:{key}:{page - PAGE}", "← Назад"))
    if page + PAGE < len(options):
        buttons.append((f"bs:{key}:{page + PAGE}", "Дальше →"))
    if choices is not None:
        buttons.extend([HOME, MENU])
    await ui.show(text, buttons, choices=choices, file=file)


async def detail(ui, issue, current, topic, index, page):
    n = issue["number"]
    label = "Спешл недели" if n == current else "Архив"
    head = f"<i>{label}  ·  {escape(title(issue))}</i>\n"
    buttons = []
    if topic in TOPICS:
        head += f"<b>{TOPICS[topic]}</b>"
        blocks = fields(issue[topic])
    elif topic == "calc":
        head += f"<b>На {index} сетов · без запаса</b>"
        blocks = shopping(issue, index)
        buttons.append((f"bs:plan:{n}", "Изменить количество"))
    else:
        drink = issue["drinks"][index]
        head += f"<b>{index + 1:02d}  {escape(drink['name'])}</b>\n{VIEWS[topic]}"
        if topic in ("mini", "full"):
            blocks = [formula(drink, topic == "full")] + fields(drink["method"])
            blocks += fields(
                [p for p in drink["status"] if p[0].startswith(("Важно", "Статус"))]
            )
        elif topic == "story":
            blocks = fields(drink["story"])
        else:
            blocks = fields(
                drink["status"] + [[r[0], r[4]] for r in drink["formula"][:-1] if r[4]]
            )
        for op, text in VIEWS.items():
            if op != topic:
                buttons.append((f"bs:{op}:{n}:{index}", text))
        if index < 2:
            buttons.append(
                (
                    f"bs:mini:{n}:{index + 1}",
                    "Следующий · " + issue["drinks"][index + 1]["name"],
                )
            )
    parts = pages(blocks) or ["В мануале этот раздел не заполнен."]
    page = min(page, len(parts) - 1)
    if len(parts) > 1:
        head += f" · {page + 1}/{len(parts)}"
        if page > 0:
            buttons.insert(0, (f"bs:{topic}:{n}:{index}:{page - 1}", "← Назад"))
        if page + 1 < len(parts):
            buttons.insert(0, (f"bs:{topic}:{n}:{index}:{page + 1}", "Продолжить →"))
    buttons.extend([(f"bs:set:{n}", "К сету"), MENU])
    await ui.show(
        head + "\n\n" + parts[page], buttons, parse_mode="HTML", edit=topic != "calc"
    )


async def load_file(ui, file, number=None):
    if not ui.admin:
        return
    try:
        buf = BytesIO()
        await ui.m.bot.download(file, destination=buf)
        result = await asyncio.to_thread(read_manual, buf.getvalue(), number)
    except (
        ValueError,
        BadZipFile,
        TelegramAPIError,
        KeyError,
        TypeError,
        IndexError,
        OSError,
    ) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "Проверьте формат XLSX."
        return await ui.show(
            "Не удалось прочитать выпуск. " + reason[:250] + " База не изменена.",
            [UPLOAD, HOME],
        )
    except Exception:
        logger.exception("B-Side workbook read failed")
        return await ui.show("Ошибка чтения XLSX. База не изменена.", [UPLOAD, HOME])
    if number is None:
        return await issue_list(ui, 0, result, file)
    issues, _, revision = catalog()
    lines = [title(result)]
    for d in result["drinks"]:
        lines.append(
            d["name"] + " · " + d["formula"][-1][2] + " " + d["formula"][-1][3]
        )
    if number in issues:
        lines.append("Заменит " + title(issues[number]) + ".")
    lines.append("Сделать этот выпуск спешлом недели для всей команды КЭП?")
    await ui.show(
        "\n\n".join(lines),
        [(f"bs:publish:{number}", "Да, опубликовать"), ("bs:home", "Отмена")],
        draft=result,
        revision=revision,
    )


async def route(ui, action):
    _, op, *args = action.split(":")
    if op == "home":
        return await issue_list(ui, 0)
    if op == "list":
        return await issue_list(ui, int(args[0]))
    if ui.admin:
        if op == "upload":
            return await ui.show(
                "Скачайте мануал The B-Side Sessions в формате Excel и пришлите его сюда. Выберите лист с выпуском и подтвердите публикацию.",
                [HOME, MENU],
            )
        if op == "choose":
            return await issue_list(
                ui, int(args[0]), ui.state["choices"], ui.state["file"]
            )
        if op == "preview":
            return await load_file(ui, ui.state["file"], int(args[0]))
        if op == "publish":
            if publish(int(args[0]), ui.state["revision"], ui.state.get("draft")):
                return await show_set(ui, notice="✅ Спешл недели обновлён.\n\n")
            return await show_set(
                ui, notice="Выпуск уже изменился. Проверьте выбор.\n\n"
            )
    n = int(args[0])
    issues, current, revision = catalog()
    if op == "set":
        return await show_set(ui, n)
    if op == "activate" and ui.admin:
        return await ui.show(
            "Сделать спешлом недели " + title(issues[n]) + "?",
            [(f"bs:publish:{n}", "Да, опубликовать"), HOME],
            revision=revision,
        )
    if op == "plan":
        return await ui.show(
            title(issues[n])
            + "\nНа сколько сетов рассчитать ингредиенты? Введите число от 1 до 999.",
            [(f"bs:set:{n}", "К сету"), MENU],
            plan=n,
            revision=revision,
        )
    index = int(args[1]) if len(args) > 1 else 0
    page = int(args[2]) if len(args) > 2 else 0
    return await detail(ui, issues[n], current, op, index, page)


async def calculate(ui, text):
    if (
        not text.isascii()
        or not text.isdigit()
        or len(text) > 3
        or not 1 <= int(text) <= 999
    ):
        return await ui.m.answer(
            "Введите целое число от 1 до 999 или вернитесь к сету."
        )
    issues, current, revision = catalog()
    if revision != ui.state["revision"]:
        return await show_set(ui, notice="Спешл обновлён. Выберите сет ещё раз.\n\n")
    return await detail(ui, issues[ui.state["plan"]], current, "calc", int(text), 0)

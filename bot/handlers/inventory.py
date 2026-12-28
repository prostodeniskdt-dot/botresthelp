import asyncio
import logging
import os
from datetime import datetime
from secrets import token_hex
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from bot.config import ADMIN_USER_IDS, REMINDER_TIMEZONE
from bot.handlers.helpers import reset_session
from bot.inventory import (
    ITEMS,
    PLACES,
    excel,
    fmt,
    quantity,
    reports,
    search,
    split_line,
    total,
    totals,
)
from bot.inventory_store import Stale, change, snapshot
from bot.keyboards import main_menu_reply

router = Router()
OWNER = os.getenv("INVENTORY_REPORT_CHAT_ID", "").strip() or (
    next(iter(ADMIN_USER_IDS)) if len(ADMIN_USER_IDS) == 1 else None
)
HOME = ("home", "📋 Инвентаризация")
BACK = ("count", "↩️ К подсчёту")
LOC = ("locations", "📍 Выбрать место")
EXPORT = ("export", "📤 Выгрузить результаты")
MISSING = ("missing", "🔎 Что не посчитано?")
MINE = ("mine0", "📝 Мои записи")
UNDO = ("undo", "↩️ Отменить последнюю запись")
TOOLS = [UNDO, MINE, LOC, HOME]
PAGE = 7


async def show(m, s, text, buttons):
    s["token"] = token_hex(8)
    s["buttons"] = [action for action, _ in buttons]
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=label, callback_data=f"inv:{s['token']}:{action}"
                )
            ]
            for action, label in buttons
        ]
    )
    await m.answer(text, reply_markup=markup, parse_mode=None)


async def home(m, session, note=""):
    current, _, rows = snapshot()
    session.update(flow="inventory", pending_switch=None, inv={"round": current})
    await show(
        m,
        session["inv"],
        note + f"📋 Инвентаризация · {len(totals(rows))} из {len(ITEMS)} позиций",
        [
            ("locations", "🧮 Начать подсчёт"),
            MINE,
            ("all0", "Все записи"),
            MISSING,
            EXPORT,
            ("reset", "🗑 Обнулить результаты"),
            ("exit", "В главное меню"),
        ],
    )


async def count(m, s, note=""):
    s.update(mode="name", pending=[], ready=[], edit=None)
    await show(
        m,
        s,
        note
        + f"📍 {PLACES[s['place']]}\nЧто считаем? Пришлите название или список, по одной позиции в строке.\n\nМартини Фиеро 1,6\nКофе в зернах 250 г\n\nЕсли проверили и остатка нет, укажите 0.",
        TOOLS,
    )


def summary(code, amount, data, place):
    p = ITEMS[code]
    values = data[code]
    return (
        f"{p.name}\nВсего было {fmt(total(values) - amount)}, добавлено {fmt(amount)}, "
        f"стало {fmt(total(values))} {p.unit}. Здесь {fmt(values[place])} {p.unit}."
    )


async def save(m, s, uid):
    additions = [(uid, s["place"], code, n) for code, n in s["ready"]]
    data = totals(change(s["round"], s["token"], add=additions))
    added = {}
    for _, _, code, n in additions:
        added[code] = added.get(code, 0) + n
    await count(
        m,
        s,
        "✅ Записано\n"
        + "\n".join(summary(k, n, data, s["place"]) for k, n in added.items())
        + "\n\n",
    )


async def choose(m, s, page):
    choices = s["choices"]
    buttons = [
        ("pick" + k, ITEMS[k].name + " · " + ITEMS[k].unit)
        for k in choices[page : page + PAGE]
    ]
    if page:
        buttons.append((f"page{page - PAGE}", "← Назад"))
    if page + PAGE < len(choices):
        buttons.append((f"page{page + PAGE}", "Дальше →"))
    s["mode"] = "retry"
    prompt = (
        "Выберите строку из бланка или уточните название."
        if choices
        else "Такой позиции нет. Попробуйте другое название."
    )
    await show(m, s, f"«{s['pending'][0][0]}»\n{prompt}", buttons + [BACK, HOME])


async def advance(m, s, uid, selected=None):
    while s["pending"]:
        name, raw = s["pending"][0]
        if not selected:
            ok, options = search(name)
            if not ok:
                s["choices"] = options
                return await choose(m, s, 0)
            selected = options[0]
        p = ITEMS[selected]
        try:
            n = quantity(raw or "", p.unit)
        except ValueError:
            s.update(mode="amount", code=selected)
            warning = "Не удалось разобрать количество. " if raw else ""
            return await show(
                m, s, warning + "Сколько записать?\n" + p.hint, [BACK, HOME]
            )
        s["ready"].append([selected, n])
        s["pending"].pop(0)
        selected = None
    if not s["quick"]:
        return await save(m, s, uid)
    s["mode"] = "preview"
    lines = [
        f"{ITEMS[k].name} — {fmt(n)} {ITEMS[k].unit}"
        + (" (все вкусы этой фасовки)" if "В АСС" in ITEMS[k].name.upper() else "")
        for k, n in s["ready"]
    ]
    await show(
        m,
        s,
        f"📍 {PLACES[s['place']]} · Проверьте перед записью\n" + "\n".join(lines),
        [("save", "✅ Записать"), ("count", "Отменить ввод")],
    )


async def handle_text(m, session, text):
    s = session["inv"]
    uid = m.from_user.id
    mode = s.get("mode")
    try:
        if s["round"] != snapshot()[0]:
            raise Stale
        if mode in ("amount", "edit"):
            p = ITEMS[s["code"]]
            try:
                n = quantity(text, p.unit)
            except ValueError:
                return await m.answer(
                    "Проверьте число и единицу. Штуки и порции вводите целыми.\n"
                    + p.hint,
                    parse_mode=None,
                )
            if mode == "edit":
                change(s["round"], s["token"], edit=(*s["edit"], n))
                return await home(
                    m, session, f"✅ Исправлено · {p.name} — {fmt(n)} {p.unit}\n"
                )
            s["pending"][0][1] = text
            return await advance(m, s, uid, s["code"])
        if mode not in ("name", "retry"):
            return await m.answer(
                "Выберите действие кнопкой или откройте «Инвентаризация» ещё раз."
            )
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if (
            len(lines) > 15
            or any(len(line) > 150 for line in lines)
            or (mode == "retry" and len(lines) != 1)
        ):
            return await m.answer(
                "Уточняйте одну позицию за раз. Новый список может содержать до 15 строк по 150 символов."
            )
        pairs = [list(split_line(line)) for line in lines]
        if mode == "retry":
            name, raw = pairs[0]
            s["pending"][0] = [name, raw or s["pending"][0][1]]
            if raw:
                s["quick"] = True
        else:
            s.update(pending=pairs, ready=[], quick=len(lines) > 1 or bool(pairs[0][1]))
        await advance(m, s, uid)
    except Stale:
        await home(
            m, session, "Подсчёт изменился. Проверьте записи перед повторным вводом.\n"
        )


async def send_lines(bot, chat, lines):
    chunk = ""
    for line in lines:
        if len(chunk) + len(line) > 3600:
            await bot.send_message(chat, chunk, parse_mode=None)
            chunk = ""
        chunk += line + "\n"
    if chunk:
        await bot.send_message(chat, chunk, parse_mode=None)


async def export(m, data):
    date = datetime.now(ZoneInfo(REMINDER_TIMEZONE)).strftime("%d.%m.%Y")
    content = await asyncio.to_thread(excel, data, date)

    async def deliver(chat):
        await m.bot.send_document(
            chat,
            BufferedInputFile(content, filename=f"Инвентаризация {date}.xlsx"),
            caption=f"Инвентаризация за {date} · {len(data)} из {len(ITEMS)}",
        )
        for missing in (False, True):
            await send_lines(m.bot, chat, reports(data, missing))

    await deliver(m.chat.id)
    if OWNER and str(OWNER) != str(m.chat.id):
        try:
            await deliver(int(OWNER))
        except (TelegramAPIError, ValueError):
            logging.getLogger(__name__).exception("Inventory copy failed")
            await m.answer(
                "Не удалось доставить полную копию руководителю. Перешлите выгрузку вручную."
            )


def description(r):
    p = ITEMS[r["code"]]
    return f"{p.name} · {fmt(r['amount'])} {p.unit} · {PLACES[r['place']]}"


def detail(r):
    return f"{description(r)}\nСотрудник {r['user']} · запись №{r['id']}"


async def records(m, s, rows, prefix, page):
    buttons = [(f"row{r['id']}", description(r)) for r in rows[page : page + PAGE]]
    if page:
        buttons.append((f"{prefix}{page - PAGE}", "← Назад"))
    if page + PAGE < len(rows):
        buttons.append((f"{prefix}{page + PAGE}", "Дальше →"))
    await show(
        m,
        s,
        f"Записей · {len(rows)}. Для исправления выберите строку."
        if rows
        else "Записей пока нет.",
        buttons + [HOME],
    )


@router.callback_query(F.data.startswith("inv:"))
async def action(callback: CallbackQuery, session: dict):
    m = callback.message
    uid = callback.from_user.id
    _, token, key = callback.data.split(":", 2)
    s = session.get("inv", {})
    if (
        session.get("flow") != "inventory"
        or token != s.get("token")
        or key not in s.get("buttons", [])
    ):
        return await callback.answer("Используйте кнопки последнего сообщения.")
    await callback.answer()
    current, rev, rows = snapshot()
    try:
        if key == "exit":
            reset_session(session)
            return await m.answer("Главное меню", reply_markup=main_menu_reply())
        if key == "home":
            return await home(m, session)
        if current != s["round"]:
            raise Stale
        if key == "locations":
            s["mode"] = None
            return await show(
                m,
                s,
                "Где будете считать?",
                [(f"loc{i}", p) for i, p in enumerate(PLACES)] + [HOME],
            )
        if key.startswith("loc"):
            s["place"] = int(key[3:])
            return await count(m, s)
        if key == "count":
            return await count(m, s)
        if key.startswith("page"):
            return await choose(m, s, int(key[4:]))
        if key.startswith("pick"):
            return await advance(m, s, uid, key[4:])
        if key == "save":
            return await save(m, s, uid)
        s["mode"] = None
        if key == "reset":
            s["rev"] = rev
            return await show(
                m,
                s,
                f"⚠️ Удалить все {len(rows)} записей для всех сотрудников во всех местах? Архива нет. Сначала сохраните выгрузку.",
                [("clear", "Да, обнулить всё"), ("home", "Нет, отменить")],
            )
        if key == "clear":
            change(current, token, reset=s["rev"])
            return await home(m, session, "Результаты обнулены.\n")
        if key in ("missing", "export"):
            data = totals(rows)
            if key == "missing":
                await send_lines(m.bot, m.chat.id, reports(data, True))
            else:
                await export(m, data)
            return await home(m, session)
        mine = [r for r in rows if r["user"] == uid]
        if key.startswith("mine"):
            return await records(m, s, mine, "mine", int(key[4:]))
        if key.startswith("all"):
            return await records(m, s, rows, "all", int(key[3:]))
        if key == "undo" or key.startswith("row"):
            if key == "undo" and not mine:
                return await count(m, s, "Своих записей пока нет.\n")
            r = (
                mine[0]
                if key == "undo"
                else next((r for r in rows if r["id"] == int(key[3:])), None)
            )
            if not r:
                raise Stale
            s.update(edit=[r["id"], r["version"]], code=r["code"], undo=key == "undo")
            buttons = (
                [("delete", "Удалить эту запись"), BACK]
                if s["undo"]
                else [
                    ("edit", "Изменить количество"),
                    ("delete", "Удалить запись"),
                    HOME,
                ]
            )
            return await show(m, s, detail(r), buttons)
        if key == "edit":
            s["mode"] = "edit"
            return await show(
                m,
                s,
                "Введите новое количество вместо прежнего.\n" + ITEMS[s["code"]].hint,
                [HOME],
            )
        if key == "delete":
            change(current, token, edit=(*s["edit"], None))
            if s["undo"]:
                return await count(m, s, "Запись отменена.\n")
            return await home(m, session, "Запись удалена.\n")
    except Stale:
        await home(
            m,
            session,
            "Данные уже изменились. Проверьте актуальные записи и повторите действие.\n",
        )

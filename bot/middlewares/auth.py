"""Resolve membership before any МЧА command, callback, session or report handler."""

import asyncio
import re
from contextlib import suppress

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ReplyKeyboardRemove

from bot import venues as v
from bot.config import ADMIN_USER_IDS
from bot.content import BTN_BACK, BTN_TRAINING
from bot.handlers import kep, kitchen
from bot.handlers.constants import MENU_BUTTONS
from bot.handlers.venues import Screen
from bot.middlewares._event import user_from_event

ADMIN_COMMANDS = {"/switch", "/bars", "/staff_list", "/staff_add", "/staff_remove"}
LOCKS = [asyncio.Lock() for _ in range(128)]


class AuthMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = user_from_event(event)
        if not user:
            return None
        async with LOCKS[user.id % len(LOCKS)]:
            return await self.dispatch(handler, event, data, user)

    async def dispatch(self, handler, event, data, user):
        cb = event.callback_query
        m = cb.message if cb else event.message
        if not m or m.chat.type != "private" or m.chat.id != user.id:
            if cb:
                await cb.answer("Откройте личный чат с ботом.")
            return None
        text = (m.text or "").strip() if not cb else ""
        pin = text if re.fullmatch("[0-9]{8}", text) else None
        entry = await v.resolve(user)
        joined = False
        if not entry and pin and user.id not in ADMIN_USER_IDS:
            with suppress(TelegramAPIError):
                await m.delete()
            entry = await v.resolve(user, pin)
            joined = bool(entry)
        if not entry or entry.get("venue", "m") not in v.BARS:
            if cb:
                return await cb.answer("Нет доступа.", show_alert=True)
            prompt = "Введите восьмизначный PIN заведения. Его выдаёт руководитель."
            if entry:
                prompt = "Доступ отозван. Обратитесь к руководителю."
            elif pin:
                prompt = "Код не принят. Проверьте PIN. После пяти попыток подождите 15 минут."
            return await m.answer(
                prompt + f"\nВаш Telegram ID · {user.id}",
                reply_markup=ReplyKeyboardRemove(),
            )
        admin = user.id in ADMIN_USER_IDS
        active, state = v.view(user.id)
        bar = active if admin else entry.get("venue", "m")
        ui = Screen(m, user, bar, state, admin)
        if joined:
            return await ui.home("✅ Доступ открыт.\n")
        if cb and (cb.data or "").startswith("bar:"):
            parts = cb.data.split(":")
            actions = state.get("actions", [])
            if (
                len(parts) != 3
                or parts[1] != state.get("token")
                or state.get("venue") != bar
                or not re.fullmatch("[0-9]{1,3}", parts[2])
                or int(parts[2]) >= len(actions)
            ):
                return await cb.answer("Откройте актуальное меню · /menu")
            await cb.answer()
            action = actions[int(parts[2])]
            if action == "menu":
                return await ui.home()
            if state.get("admin_panel"):
                if admin:
                    return await ui.manage(action)
                return None
            if action.startswith("food:"):
                return await kitchen.route(ui, action)
            if bar == "k":
                return await kep.route(ui, action, "")
            return None
        if cb and bar == "k":
            return await cb.answer("Откройте меню КЭП · /menu")
        cmd = text.split()[0].split("@")[0] if text else ""
        if (
            admin
            and text
            and (
                text in (v.MANAGE, v.SWITCH)
                or cmd in ADMIN_COMMANDS
                or ("add" in state and not text.startswith("/") and text.isascii())
            )
        ):
            ui.panel = True
            return await ui.admin_text(text)
        if bar == "m":
            if cb and cb.data in ("lb:food", "lb:food_train"):
                await cb.answer()
                return await kitchen.route(
                    ui, "food:catalog" if cb.data == "lb:food" else "food:train"
                )
            if text == BTN_TRAINING:
                return await kitchen.route(ui, "food:train")
        if (
            state.get("food_search")
            and state.get("venue") == bar
            and text
            and not text.startswith("/")
            and text not in MENU_BUTTONS
            and text not in (BTN_BACK, BTN_TRAINING, kep.specials.BUTTON)
        ):
            if len(text) > 100:
                return await m.answer("Сократите запрос до 100 символов.")
            return await kitchen.listing(ui, query=text)
        if bar == "k":
            return await kep.route(ui, None, text)
        if state and (not cb or state.get("food_search")):
            v.remember(user.id, bar, {})
        data["membership_version"] = entry.get("version")
        return await handler(event, data)

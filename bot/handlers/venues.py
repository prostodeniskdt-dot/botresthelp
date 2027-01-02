"""Private venue navigation. Only МЧА updates fall through to the original routers."""

import re
import secrets

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    KeyboardButton,
    LinkPreviewOptions,
    ReplyKeyboardMarkup,
)

from bot import venues as v
from bot.config import ADMIN_USER_IDS
from bot.keyboards import main_menu_reply
from bot.storage import load_allowed_users

PANEL = ("panel", "⚙️ Управление доступом")
MENU = ("menu", "В меню")
PAGE = 8


class Screen:
    def __init__(self, message, user, bar, state, admin):
        self.m = message
        self.uid = user.id
        self.bar = bar
        self.state = state
        self.admin = admin
        self.panel = state.get("admin_panel", False)

    async def show(
        self,
        text,
        buttons,
        *,
        edit=False,
        parse_mode=None,
        photo=None,
        replace_photo=False,
        disable_preview=False,
        **state,
    ):
        token = secrets.token_hex(6)
        state.update(
            admin_panel=self.panel,
            token=token,
            actions=[key for key, _ in buttons],
            venue=self.bar,
        )
        keyboard = []
        for i, (action, title) in enumerate(buttons):
            button = InlineKeyboardButton(text=title, callback_data=f"bar:{token}:{i}")
            if (
                i
                and action.startswith(("tab:", "food:tab:", "guide:tab:"))
                and buttons[i - 1][0].startswith(("tab:", "food:tab:", "guide:tab:"))
                and len(keyboard[-1]) == 1
                and len(title) + len(keyboard[-1][0].text) < 29
            ):
                keyboard[-1].append(button)
            else:
                keyboard.append([button])
        markup = InlineKeyboardMarkup(inline_keyboard=keyboard)
        v.remember(self.uid, self.bar, state)
        kwargs = {"reply_markup": markup, "parse_mode": parse_mode}
        if disable_preview and not photo:
            kwargs["link_preview_options"] = LinkPreviewOptions(is_disabled=True)
        if edit:
            try:
                if photo and self.m.photo:
                    if replace_photo:
                        return await self.m.edit_media(
                            media=InputMediaPhoto(
                                media=photo, caption=text, parse_mode=parse_mode
                            ),
                            reply_markup=markup,
                        )
                    return await self.m.edit_caption(caption=text, **kwargs)
                return await self.m.edit_text(text, **kwargs)
            except TelegramBadRequest:
                pass
        if photo:
            try:
                return await self.m.answer_photo(photo, caption=text, **kwargs)
            except TelegramBadRequest:
                pass
        return await self.m.answer(text, **kwargs)

    async def home(self, note=""):
        from bot.handlers.kep import KEYS

        v.remember(self.uid, self.bar, {})
        if self.bar == "m":
            markup = main_menu_reply(admin=self.admin)
            title = "МЧА · Мычара"
        else:
            rows = list(KEYS)
            if self.admin:
                rows.append([v.SWITCH, v.MANAGE])
            markup = ReplyKeyboardMarkup(
                keyboard=[[KeyboardButton(text=x) for x in row] for row in rows],
                resize_keyboard=True,
                input_field_placeholder="КЭП · Выберите раздел",
            )
            title = "🎸 КЭП"
        await self.m.answer(
            note + title + "\nВыберите раздел.", reply_markup=markup, parse_mode=None
        )

    async def staff(self, bar, page=0):
        users = [u for u in await load_allowed_users() if u.get("venue", "m") == bar]
        buttons = []
        for u in users[page : page + PAGE]:
            target = str(u.get("user_id") or "@" + v.handle(u.get("username")))
            buttons.append(
                (f"person:{bar}:{target}:{u.get('version', '0')}", v.label(u))
            )
        if page:
            buttons.append((f"staff:{bar}:{page - PAGE}", "← Назад"))
        if page + PAGE < len(users):
            buttons.append((f"staff:{bar}:{page + PAGE}", "Дальше →"))
        heading = v.BARS.get(bar, "Доступ отозван")
        if bar in v.BARS:
            buttons.append((f"add:{bar}", "➕ Добавить сотрудника"))
        await self.show(
            f"{heading} · {len(users)}\nВыберите сотрудника для изменения доступа.",
            buttons + [PANEL],
        )

    async def manage(self, action):
        if not self.admin:
            return
        parts = action.split(":")
        op = parts[0]
        if op == "switch":
            await self.show(
                f"Сейчас открыто {v.BARS[self.bar]}. Куда перейти?",
                [("go:m", "МЧА · Мычара"), ("go:k", "🎸 КЭП"), PANEL],
            )
        elif op == "go":
            self.bar = parts[1]
            await self.home()
        elif op == "panel":
            with v.database() as db:
                enabled = {r[0] for r in db.execute("SELECT bar FROM pins")}
            buttons = [
                (f"staff:{k}:0", f"👥 Сотрудники {name}") for k, name in v.BARS.items()
            ]
            buttons.append(("staff:blocked:0", "Отозванный доступ"))
            for k, name in v.BARS.items():
                buttons.append(
                    (
                        "pin:" + k,
                        ("🔄 Заменить" if k in enabled else "🔑 Выпустить")
                        + f" PIN · {name}",
                    )
                )
                if k in enabled:
                    buttons.append(("off:" + k, "Закрыть вход по PIN · " + name))
            await self.show(
                "Управление доступом\nPIN нужен только новым сотрудникам. Уже зарегистрированные сохранят доступ при смене кода.",
                buttons + [("switch", v.SWITCH), MENU],
            )
        elif op in ("pin", "off"):
            bar = parts[1]
            prompt = (
                "Выпустить новый код? Предыдущий перестанет работать."
                if op == "pin"
                else "Закрыть регистрацию по коду?"
            )
            await self.show(
                v.BARS[bar] + " · " + prompt,
                [("confirm:" + action, "Да, продолжить"), PANEL],
            )
        elif op == "confirm":
            _, kind, bar = parts
            if kind == "pin":
                pin = await v.rotate(bar)
                await self.show(
                    f"{v.BARS[bar]} · PIN для первого входа\n\n{pin}\n\nПередайте сотрудникам лично. Код показывается один раз. После регистрации можно закрыть вход по PIN.",
                    [PANEL, MENU],
                )
            else:
                await v.disable(bar)
                await self.show("Вход по PIN закрыт · " + v.BARS[bar], [PANEL])
        elif op == "staff":
            await self.staff(parts[1], int(parts[2]))
        elif op == "add":
            await self.show(
                "Пришлите числовой Telegram ID сотрудника для "
                + v.BARS[parts[1]]
                + ".",
                [PANEL],
                add=parts[1],
            )
        elif op == "person":
            _, bar, target, version = parts
            if target.isdigit() and int(target) in ADMIN_USER_IDS:
                return await self.show(
                    "Это администратор. Права задаются на сервере.", [PANEL]
                )
            options = {**v.BARS, "blocked": "Отозвать доступ"}
            await self.show(
                "Сотрудник " + target,
                [
                    (
                        f"ask:{k}:{target}:{version}",
                        ("Открыть доступ · " if k in v.BARS else "") + title,
                    )
                    for k, title in options.items()
                    if k != bar
                ]
                + [PANEL],
            )
        elif op == "ask":
            _, bar, target, version = parts
            title = (
                "Отозвать доступ"
                if bar == "blocked"
                else "Открыть доступ только в " + v.BARS[bar]
            )
            await self.show(
                f"{title} для {target}? Текущий прогресс чек-листов будет сброшен.",
                [(f"apply:{bar}:{target}:{version}", "Подтвердить"), PANEL],
            )
        elif op == "apply":
            _, bar, target, version = parts
            await self.show(
                await v.change_member(target, bar, expected=version), [PANEL]
            )

    async def admin_text(self, text):
        cmd, *args = text.split()
        cmd = cmd.split("@")[0]
        if text == v.SWITCH or cmd == "/switch":
            return await self.manage("switch")
        if text == v.MANAGE or cmd in ("/bars", "/staff_list"):
            return await self.manage("panel")
        if cmd in ("/staff_add", "/staff_remove"):
            if not args:
                return await self.show(
                    "Укажите ID или @username после команды.", [PANEL]
                )
            target = next((x for x in args if x.isdigit()), args[0])
            username = next((x for x in args if x.startswith("@")), None)
            adding = cmd == "/staff_add"
            result = await v.change_member(
                target,
                self.bar if adding else "blocked",
                adding=adding,
                username=username,
            )
            return await self.show(result, [PANEL, MENU])
        if "add" in self.state:
            if not re.fullmatch(r"[1-9][0-9]{0,15}", text):
                return await self.show(
                    "Нужен числовой Telegram ID.", [PANEL], add=self.state["add"]
                )
            return await self.show(
                await v.change_member(text, self.state["add"], adding=True),
                [PANEL, MENU],
            )

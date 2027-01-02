from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from bot.content import (
    BTN_BACK,
    BTN_CLOSING,
    BTN_INVENTORY,
    BTN_INVOICES,
    BTN_LIBRARY,
    BTN_LINE,
    BTN_MOVE,
    BTN_OPENING,
    BTN_TRAINING,
    BTN_TTK,
    BTN_WRITE_OFF,
    RATING_LABELS,
)
from bot.venues import MANAGE, SWITCH


def main_menu_reply(admin: bool = False) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text=BTN_OPENING),
                KeyboardButton(text=BTN_CLOSING),
            ],
            [
                KeyboardButton(text=BTN_LINE),
                KeyboardButton(text=BTN_TTK),
            ],
            [
                KeyboardButton(text=BTN_INVOICES),
                KeyboardButton(text=BTN_MOVE),
                KeyboardButton(text=BTN_WRITE_OFF),
            ],
            [KeyboardButton(text=BTN_LIBRARY), KeyboardButton(text=BTN_INVENTORY)],
            [KeyboardButton(text=BTN_TRAINING), KeyboardButton(text=BTN_BACK)],
            *([[KeyboardButton(text=SWITCH), KeyboardButton(text=MANAGE)]] if admin else []),
        ],
        resize_keyboard=True,
        input_field_placeholder="Выберите действие",
    )


def line_rating_inline() -> InlineKeyboardMarkup:
    rows = []
    row = []
    for value, label in RATING_LABELS.items():
        row.append(InlineKeyboardButton(text=label, callback_data=f"line_rate:{value}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_switch_inline(action: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Да, переключить", callback_data=f"switch_yes:{action}"),
                InlineKeyboardButton(text="Нет", callback_data="switch_no"),
            ]
        ]
    )


"""The Abbey Road Bar wall gallery, with the original handbook a tap away."""

import asyncio
import json
import re
from functools import lru_cache
from html import escape
from http.client import HTTPException
from pathlib import Path

from aiogram.types import FSInputFile

from bot.handlers.classic_photos import download_photo
from bot.handlers.venues import MENU

ROOT = Path(__file__).resolve().parents[1]
PHOTOS = ROOT / "kep_photos" / "walls"
GALLERY = json.loads((ROOT / "kep_walls.json").read_text(encoding="utf-8"))
GUIDES = {
    "14. МУЗЫКА НА СТЕНАХ: ПОРТРЕТЫ И ИХ ИСТОРИИ": (
        "🏛 О галерее Abbey Road Bar",
        ("Что искать на стенах", "От блюза до метала", "Что известно о датах"),
    ),
    "КАК РАССКАЗЫВАТЬ О ПОРТРЕТАХ ГОСТЯМ": (
        "💬 Как говорить с гостем",
        ("Первые 15–30 секунд", "Если гость заинтересовался"),
    ),
}


def entry(row):
    if row["section"] == "walls" and row["id"] < 0:
        return GALLERY.get(row["title"])


def label(row):
    item = entry(row)
    if item:
        return row["title"][:2] + "  " + item["label"]
    if row["section"] == "walls" and row["id"] < 0 and row["title"] in GUIDES:
        return GUIDES[row["title"]][0]
    return row["title"][:62]


def search_terms(row):
    item = entry(row)
    if not item:
        return ""
    return " ".join(
        [item["label"], item["subtitle"], item["history"], item["look"]]
        + [track for track, _ in item["listen"]]
        + [portrait["bio"] for portrait in item["portraits"]]
    )


def handbook(row):
    """Preserve imported prose, breaking up long paragraphs and staff notes."""
    guide = GUIDES.get(row["title"])
    heading = guide[0] if guide else label(row)
    titles = guide[1] if guide else ("На стене", "О музыканте")
    blocks = [f"<b>{escape(heading)}</b>"]
    for i, paragraph in enumerate(row["body"].split("\n\n")):
        title = titles[i] if i < len(titles) else "Связь с баром"
        body = escape(paragraph)
        # The source mentions a likely inspiration, not a confirmed original.
        body = body.replace(
            "Портрет связан с нью-йоркской съёмкой Bob Gruen 1974 года.",
            "Портрет напоминает нью-йоркские снимки Боба Груэна 1974 года.",
        )
        parts = re.split(
            r"(?:^| )(?=(?:Гостю|Для обучения|Для команды|Послушать): )", body
        )
        if parts[0]:
            body = re.sub(
                r"(?<=\.) (?=Для знакомства |Из сольных записей |В нашем интерьере |В нашем баре )",
                "\n\n",
                parts[0],
            )
            blocks.append(f"<b>{title}</b>\n{body}")
        for note in parts[1:]:
            name, _, value = note.partition(": ")
            if name == "Гостю":
                value = re.sub(r"^(«[^»]+»)", r"<blockquote>\1</blockquote>", value)
            blocks.append(f"<b>{name}</b>\n{value}")
    return "\n\n".join(blocks)


def caption(item, view):
    lines = [f"<b>{escape(item['label'])}</b>\n<i>{escape(item['subtitle'])}</i>"]
    if view == "listen":
        lines.append("<b>🎧 Что послушать</b>")
        for name, note in item["listen"]:
            lines.append(f"<b>{escape(name)}</b>\n{escape(note)}")
    elif view.startswith("artist"):
        portrait = item["portraits"][int(view[6:])]
        lines = [
            f"<b>{escape(portrait['name'])}</b>\n<i>{escape(item['subtitle'])}</i>",
            escape(portrait["bio"]),
            f'<i>Фото для сравнения</i> · <a href="{escape(portrait["page"])}">{escape(portrait["credit"])}</a>',
        ]
    else:
        lines.extend(
            [
                "<b>На стене</b>\n" + escape(item["look"]),
                "<b>Короткая история</b>\n" + escape(item["history"]),
                "<b>Гостю за 15 секунд</b>\n<blockquote>"
                + escape(item["guest"])
                + "</blockquote>",
            ]
        )
    return "\n\n".join(lines)


# Only external editorial photos need a download. Wall photos ship with the bot.
@lru_cache(maxsize=12)
def portrait_file(url):
    return download_photo(url)


async def show(ui, row, rows, tab):
    state = ui.state
    item = entry(row)
    view = tab or "wall"
    photo = media = None
    buttons = []
    key = f"tab:{row['id']}:"
    if not item or view == "book":
        text = handbook(row)
    else:
        text = caption(item, view)
        media = item["photo"]
        photo = FSInputFile(PHOTOS / media)
        if view.startswith("artist"):
            portrait = item["portraits"][int(view[6:])]
            media = portrait["image"]
            try:
                photo = await asyncio.to_thread(portrait_file, media)
            except (OSError, HTTPException):
                # Telegram can fetch directly. The caption also links to the source.
                photo = media
    if item:
        if view != "wall":
            buttons.append((key + "wall", "🖼 На стене бара"))
        for i, portrait in enumerate(item["portraits"]):
            if view != f"artist{i}":
                buttons.append((key + f"artist{i}", "📷 " + portrait["name"]))
        if view != "listen":
            buttons.append((key + "listen", "🎧 Что послушать"))
        if view != "book":
            buttons.append((key + "book", "📖 Из барбука"))
        if state["section"] == "walls" and not state.get("query"):
            gallery = [r for r in rows if entry(r)]
            index = next(i for i, r in enumerate(gallery) if r["id"] == row["id"])
            if len(gallery) > 1:
                nxt = gallery[(index + 1) % len(gallery)]
                buttons.append(
                    (f"tab:{nxt['id']}:wall", "Дальше → " + entry(nxt)["label"])
                )
    buttons.extend([("page:" + str(state["page"]), "К списку"), MENU])
    await ui.show(
        text,
        buttons,
        parse_mode="HTML",
        photo=photo,
        edit=bool(tab and photo and ui.m.photo),
        replace_photo=media != state.get("wall_media"),
        wall_media=media,
        section=state["section"],
        page=state["page"],
        query=state["query"],
    )

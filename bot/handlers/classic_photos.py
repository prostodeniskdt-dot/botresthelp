"""Serving references for КЭП. Keep the house recipe independent of the photo."""

import asyncio
import json
from html import escape
from http.client import HTTPException
from pathlib import Path
from urllib.request import urlopen

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import BufferedInputFile

from bot.venues import database

PHOTOS = json.loads(
    (Path(__file__).resolve().parents[1] / "kep_classic_photos.json").read_text(
        encoding="utf-8"
    )
)


def caption(row, source):
    lines = [
        f"📷 <b>{escape(row['title'])}</b> · пример подачи",
        f"Фото · {source}",
        "",
        "<b>У нас в КЭП</b>",
    ]
    for line in row["body"].split("\n\nИстория коктейля")[0].splitlines():
        if line.startswith(("Бокал: ", "Лёд: ", "Украшение: ")):
            lines.append(escape(line))
    lines.append("\n<i>Цвет и оформление могут отличаться. Готовим по нашей ТТК.</i>")
    return "\n".join(lines)


def download_photo(url):
    # Some image hosts refuse Telegram's own URL fetcher. Only use bundled URLs.
    limit = 5_000_000
    with urlopen(url, timeout=6) as response:
        data = response.read(limit + 1)
    if len(data) > limit or not data.startswith(b"\xff\xd8"):
        raise OSError("Expected a JPEG up to 5 MB")
    return BufferedInputFile(data, filename="cocktail.jpg")


async def send_reference(message, row):
    """Return a link for the card if the photo is temporarily unavailable."""
    photo = PHOTOS.get(row["title"])
    if not photo:
        return ""
    source = f'<a href="{escape(photo["page"])}">{escape(photo["source"])}</a>'
    text = caption(row, source)
    url = photo["image"]
    key = (message.bot.id, url)
    with database() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS kep_photos("
            "bot INTEGER, url TEXT, file_id TEXT, PRIMARY KEY(bot,url))"
        )
        cached = db.execute(
            "SELECT file_id FROM kep_photos WHERE bot=? AND url=?", key
        ).fetchone()
    try:
        if cached:
            try:
                await message.answer_photo(cached[0], caption=text, parse_mode="HTML")
                return ""
            except TelegramBadRequest:
                # A stale Telegram file_id can be replaced from the original.
                pass
        try:
            sent = await message.answer_photo(url, caption=text, parse_mode="HTML")
        except TelegramBadRequest:
            image = await asyncio.to_thread(download_photo, url)
            sent = await message.answer_photo(image, caption=text, parse_mode="HTML")
    except (TelegramAPIError, OSError, HTTPException):
        return f"\n\n📷 Пример подачи · {source}"
    if getattr(sent, "photo", None):
        with database() as db:
            db.execute(
                "INSERT OR REPLACE INTO kep_photos VALUES(?,?,?)",
                (*key, sent.photo[-1].file_id),
            )
    return ""

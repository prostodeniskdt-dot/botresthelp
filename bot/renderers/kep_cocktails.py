"""Different views of a single КЭП recipe. The stored recipe stays authoritative."""

import json
import re
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICE = json.loads((ROOT / "kep_service.json").read_text(encoding="utf-8"))
TABS = {
    "recipe": "📋 ТТК",
    "history": "📖 История",
    "taste": "👅 Вкус",
    "guest": "💬 Как предложить гостю",
}
FAMILIES = (
    "Аперитивы и Negroni",
    "Spritz и игристые",
    "Хайболы и лонги",
    "Collins и Fizz",
    "Сауэры и цитрусы",
    "Martini",
    "Old Fashioned и крепкая классика",
    "Manhattan и вермуты",
    "Тропические и Tiki",
    "Кофе и десерты",
    "Безалкогольная классика",
)


def photo_path(title):
    slug = re.sub("[^a-z0-9]+", "-", title.lower()).strip("-")
    path = ROOT / "kep_photos" / (slug + ".png")
    return path if path.is_file() else None


def family(body):
    code = body[:2]
    if code.isascii() and code.isdigit() and 1 <= int(code) <= len(FAMILIES):
        return FAMILIES[int(code) - 1]
    return body.splitlines()[0]


def recipe_parts(body):
    recipe, _, rest = body.partition("\n\nИстория коктейля\n")
    history, _, taste = rest.partition("\n\nКак складывается вкус\n")
    return recipe, history, taste


def recipe_html(recipe):
    blocks = recipe.split("\n\n", 2)
    if len(blocks) != 3 or " — " not in blocks[1]:
        return escape(recipe)
    _, ingredients, details = blocks
    lines = ["<b>Состав</b>"]
    for line in ingredients.splitlines():
        item, sep, amount = line.rpartition(" — ")
        if sep:
            lines.append(f"• {escape(item)}  ·  <b>{escape(amount)}</b>")
        else:
            lines.append(escape(line))
    lines.extend(["", "<b>Приготовление и подача</b>"])
    for line in details.splitlines():
        label, sep, value = line.partition(": ")
        if sep:
            lines.append(f"<b>{escape(label)}</b>  ·  {escape(value)}")
        else:
            lines.append(escape(line))
    return "\n".join(lines)


def story_html(body):
    track, _, rest = body.partition("\n\n")
    paragraphs = [f"🎵 <i>{escape(track)}</i>"]
    for paragraph in rest.split("\n\n"):
        label, sep, value = paragraph.partition(": ")
        if sep and label in ("Гостю", "Кому", "Примечание для команды"):
            paragraphs.append(f"<b>{escape(label)}</b>\n{escape(value)}")
        else:
            paragraphs.append(escape(paragraph))
    return "\n\n".join(paragraphs)


def paragraphs(text):
    """Break long explanations into short paragraphs at sentence boundaries."""
    result = []
    for line in text.splitlines():
        current = ""
        for sentence in re.split(r"(?<=[.!?]) (?=[А-ЯЁA-Z])", line):
            if current and len(current) + len(sentence) > 310:
                result.append(current)
                current = ""
            current = (current + " " + sentence).strip()
        if current:
            result.append(current)
    return "\n\n".join(escape(s) for s in result)


def taste_html(taste, notes):
    if not taste:
        return escape(notes["taste"])
    first, _, more = taste.partition("\n")
    first = re.sub(r"^(Ощущение гостя|Ожидаемый вкус|Ожидаемый профиль): ", "", first)
    parts = []
    if notes.get("aroma"):
        parts.append("<b>Аромат</b>\n" + escape(notes["aroma"]))
    parts.append("<b>Первое впечатление</b>\n" + escape(first[:1].upper() + first[1:]))
    if more:
        parts.append("<b>Как складывается вкус</b>\n" + paragraphs(more))
    return "\n\n".join(parts)


def guest_html(notes):
    parts = [
        "<b>Кому предложить</b>\n" + escape(notes["who"]),
        "<b>Фраза для гостя</b>\n<blockquote>"
        + escape(notes["guest"])
        + "</blockquote>",
    ]
    if notes.get("alternative"):
        parts.append("<b>Что предложить вместо</b>\n" + escape(notes["alternative"]))
    return "\n\n".join(parts)


def cocktail_views(row, partner=None):
    """Return only the tabs for which we have source material."""
    is_story = row["section"] == "stories"
    recipe = partner if is_story else row
    story = row if is_story else partner
    title = recipe["title"] if recipe else row["title"]
    notes = SERVICE.get(title, {})
    views = {}
    if recipe:
        raw, history, taste = recipe_parts(recipe["body"])
        views["recipe"] = recipe_html(raw)
        if notes.get("tip"):
            views["recipe"] += "\n\n<b>На что обратить внимание</b>\n" + escape(
                notes["tip"]
            )
        if history:
            views["history"] = "<b>История коктейля</b>\n" + paragraphs(history)
        if taste or notes.get("taste"):
            views["taste"] = taste_html(taste, notes)
    if story:
        views["history"] = story_html(story["body"])
    if notes:
        views["guest"] = guest_html(notes)
    subtitle = family(recipe["body"]) if recipe else "Коктейли и музыка"
    head = f"<b>{escape(title)}</b>\n<i>{escape(subtitle)}</i>\n\n"
    return {key: head + body for key, body in views.items()}

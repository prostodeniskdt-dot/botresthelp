from __future__ import annotations

import html
import logging
from typing import Any

from aiogram import Router
from aiogram.filters import BaseFilter, Command
from aiogram.types import Message

from bot.config import LIBRARY_SEED_PATH, TTK_SEED_PATH
from bot.library_data import import_library_from_path
from bot.storage import ensure_data_dir
from bot.ttk_data import import_ttk_from_path, load_ttk_store

router = Router()
logger = logging.getLogger(__name__)


class IsBotAdmin(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        from bot.config import ADMIN_USER_IDS

        u = message.from_user
        return u is not None and u.id in ADMIN_USER_IDS


@router.message(Command("admin_import_library"), IsBotAdmin())
async def admin_import_library(message: Message) -> None:
    """Перезагрузить библиотеку из library_seed_data.json или из приложенного JSON."""
    doc = message.document
    if doc is not None:
        suffix = (doc.file_name or "").lower()
        if not suffix.endswith(".json"):
            await message.answer("Нужен файл .json с полем library_items 📎")
            return
        try:
            from bot.config import DATA_DIR

            ensure_data_dir()
            file = await message.bot.get_file(doc.file_id)
            assert file.file_path
            from io import BytesIO

            buf = BytesIO()
            await message.bot.download_file(file.file_path, buf)
            import_path = DATA_DIR / "_library_import_tmp.json"
            import_path.write_bytes(buf.getvalue())
            count, name = await import_library_from_path(import_path)
            import_path.unlink(missing_ok=True)
        except Exception:
            logger.exception("admin_import_library document failed")
            await message.answer("Не удалось импортировать JSON 😕")
            return
        await message.answer(f"✅ Библиотека обновлена из файла: {count} позиций → {name}")
        return

    if not LIBRARY_SEED_PATH.is_file():
        await message.answer(
            "Приложите JSON-документ или положите library_seed_data.json в корень проекта 📎",
        )
        return
    try:
        count, name = await import_library_from_path(LIBRARY_SEED_PATH)
    except Exception:
        logger.exception("admin_import_library seed failed")
        await message.answer("Не удалось импортировать из seed 😕")
        return
    await message.answer(f"✅ Библиотека обновлена из seed: {count} позиций → {name}")


@router.message(Command("admin_import_ttk"), IsBotAdmin())
async def admin_import_ttk(message: Message) -> None:
    doc = message.document
    if doc is not None:
        suffix = (doc.file_name or "").lower()
        if not suffix.endswith(".json"):
            await message.answer("Нужен файл .json с полями categories и items 📎")
            return
        try:
            from bot.config import DATA_DIR

            ensure_data_dir()
            file = await message.bot.get_file(doc.file_id)
            assert file.file_path
            from io import BytesIO

            buf = BytesIO()
            await message.bot.download_file(file.file_path, buf)
            import_path = DATA_DIR / "_ttk_import_tmp.json"
            import_path.write_bytes(buf.getvalue())
            stats, name = await import_ttk_from_path(import_path)
            import_path.unlink(missing_ok=True)
        except Exception:
            logger.exception("admin_import_ttk document failed")
            await message.answer("Не удалось импортировать JSON 😕")
            return
        await message.answer(_format_ttk_import_result(stats, name))
        return

    if not TTK_SEED_PATH.is_file():
        await message.answer(
            "Приложите JSON-документ или положите ttk_seed_data.json в корень проекта 📎",
        )
        return
    try:
        stats, name = await import_ttk_from_path(TTK_SEED_PATH)
    except Exception:
        logger.exception("admin_import_ttk seed failed")
        await message.answer("Не удалось импортировать из seed 😕")
        return
    await message.answer(_format_ttk_import_result(stats, name))


def _format_ttk_import_result(stats: Any, filename: str) -> str:
    empty = len(stats.empty_ingredients)
    return (
        "✅ ТТК обновлены\n"
        f"Файл: {html.escape(filename)}\n"
        f"Категорий создано: {stats.categories_created}\n"
        f"Категорий обновлено: {stats.categories_updated}\n"
        f"Позиций создано: {stats.items_created}\n"
        f"Позиций обновлено: {stats.items_updated}\n"
        f"Старых скрыто: {stats.items_archived}\n"
        f"Пустых составов: {empty}"
    )


@router.message(Command("ttk_check"), IsBotAdmin())
async def ttk_check(message: Message) -> None:
    store = await load_ttk_store()
    source_meta = store.meta.get("source")
    if isinstance(source_meta, dict):
        source = source_meta.get("file") or source_meta.get("file_name") or source_meta.get("role")
    else:
        source = store.meta.get("import_source") or source_meta
    all_categories = store.meta.get("all_categories") or store.categories
    lines = [
        "📋 <b>Проверка ТТК</b>",
        "",
        f"Источник: {html.escape(str(source or 'не указан'))}",
        f"Дата обновления: {html.escape(str(store.meta.get('updated_at') or 'не указана'))}",
        f"Активных карточек: {len(store.active_items)}",
        f"Разделов в меню: {len(store.categories)}",
        "",
    ]
    errors = 0
    empty_sections: list[str] = []
    for cat in all_categories:
        cat_id = str(cat.get("id") or "")
        count = len(store.items_in_category(cat_id))
        expected = int(cat.get("items_count") or cat.get("item_count") or 0)
        title = html.escape(str(cat.get("title") or cat_id))
        lines.append(f"{title} — {count}" + (f" (ожид. {expected})" if expected else ""))
        if expected and count != expected:
            errors += 1
        if count == 0:
            empty_sections.append(title)

    empty_ings = [
        str(item.get("title") or item.get("id"))
        for item in store.active_items
        if not item.get("ingredients")
    ]
    from collections import Counter

    title_counts = Counter(
        str(item.get("title") or "").strip().lower() for item in store.active_items if item.get("title")
    )
    dupes = [title for title, cnt in title_counts.items() if cnt > 1]
    long_cards = 0
    try:
        from bot.renderers.ttk_renderer import ttk_card_is_long

        long_cards = sum(1 for item in store.active_items if ttk_card_is_long(item))
    except Exception:
        logger.exception("ttk_check long cards failed")

    lines.extend(
        [
            "",
            f"Пустые разделы: {', '.join(empty_sections) if empty_sections else 'нет'}",
            f"Без ингредиентов: {len(empty_ings)}",
            f"Дубли названий: {len(dupes)}",
            f"Длинные карточки: {long_cards}",
            f"Старые скрытые позиции: {store.archived_count}",
            f"Ошибки сверки разделов: {errors}",
        ]
    )
    await message.answer("\n".join(lines), parse_mode="HTML")

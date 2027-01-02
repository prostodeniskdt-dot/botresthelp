import json
import os
import re
import tempfile
import unittest
from html import escape
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, Update

os.environ.setdefault("BOT_TOKEN", "1:dummy")
os.environ.setdefault("ADMIN_GROUP_CHAT_ID", "-1")

from bot import storage, venues
from bot.config import ADMIN_USER_IDS
from bot.content import BTN_INVENTORY, BTN_LIBRARY, BTN_OPENING, BTN_TTK
from bot.handlers import classic_photos, kef_guide, kep, kitchen, specials, walls
from bot.main import bot, dp
from bot.renderers.kep_cocktails import TABS, cocktail_views, photo_path

OWNER = next(iter(ADMIN_USER_IDS))
PACK = {
    "format": "kep-v1",
    "cards": [
        {"section": "walls", "title": "Портрет", "body": "История портрета"},
        {"section": "quiz", "title": "Вопрос", "body": "Ответ"},
        {"section": "classic", "title": "Лимонад", "body": "Состав"},
    ],
}


class TestVenues(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        users = folder / "allowed_users.json"
        users.write_text(
            json.dumps(
                {
                    "users": [
                        {"user_id": OWNER},
                        {"user_id": 12001},
                        {"user_id": 12002, "venue": "k"},
                    ]
                }
            )
        )
        for module, values in [
            (
                storage,
                {
                    "DATA_DIR": folder,
                    "ALLOWED_USERS_PATH": users,
                    "SESSIONS_PATH": folder / "sessions.json",
                    "_sessions_cache": None,
                    "_allowed_users_cache": None,
                    "_sessions_dirty": False,
                    "_flush_task": None,
                },
            ),
            (venues, {"DB": folder / "bot.db", "ALLOWED_USERS_PATH": users}),
        ]:
            self.enterContext(patch.multiple(module, **values))
        out = self.out = []
        self.number = 0

        async def send(bot, method, **kwargs):
            out.append(method)
            return True

        self.upload = json.dumps(PACK).encode()

        async def download(bot, file, destination, **kwargs):
            destination.write(self.upload)

        self.enterContext(patch.object(type(bot), "__call__", send))
        self.enterContext(patch.object(type(bot), "download", download))

    async def asyncTearDown(self):
        await storage.flush_sessions()

    async def feed(
        self, uid, text=None, callback=None, doc=False, group=False, photo=False
    ):
        self.number += 1
        user = {"id": uid, "first_name": "Сотрудник", "is_bot": False}
        msg = {
            "from": user,
            "chat": {
                "type": "group" if group else "private",
                "id": -5 if group else uid,
            },
            "date": 1700000000,
            "text": text,
            "message_id": self.number,
        }
        if doc:
            msg["document"] = {
                "file_name": doc if isinstance(doc, str) else "KEP.json",
                "file_id": "doc",
                "file_unique_id": "d",
                "file_size": 500,
            }
        if photo:
            msg["photo"] = [
                {
                    "file_id": "cocktail",
                    "file_unique_id": "c",
                    "width": 960,
                    "height": 1280,
                }
            ]
        if callback:
            event = {
                "callback_query": {
                    "from": user,
                    "id": str(self.number),
                    "chat_instance": "test",
                    "message": msg,
                    "data": callback,
                }
            }
        else:
            event = {"message": msg}
        self.out.clear()
        await dp.feed_update(
            bot, Update.model_validate(dict(update_id=self.number, **event))
        )
        if not group:
            self.assertTrue(self.out)
        return self.out[-1] if self.out else None

    async def press(self, uid, title, *, photo=False):
        button = next(
            b
            for row in self.out[-1].reply_markup.inline_keyboard
            for b in row
            if title in b.text
        )
        return await self.feed(uid, callback=button.callback_data, photo=photo)

    async def test_bundled_pack(self):
        rows = kep.parse_cards(kep.SEED.read_bytes())
        self.assertEqual(sum(kep.GROUP[r[0]] == "ttk" for r in rows), 115)
        self.assertEqual(kep.ensure_seed(), len(rows))
        self.assertEqual(kep.ensure_seed(), 0)
        with venues.database() as db:
            stored = db.execute("SELECT section,title,body FROM cards ORDER BY id DESC")
            self.assertEqual(list(map(tuple, stored)), rows)
        await self.feed(12002, BTN_TTK)
        await self.feed(12002, "негрони")
        self.assertIn("Campari", (await self.press(12002, "Negroni")).text)

    async def test_upgrade_from_recipes_to_full_pack(self):
        rows = kep.parse_cards(kep.SEED.read_bytes())
        recipes = [r for r in rows if kep.GROUP[r[0]] == "ttk"]
        kep.replace_pack(recipes)
        with venues.database() as db:
            old = list(map(tuple, db.execute("SELECT * FROM cards ORDER BY id")))
        self.assertEqual(kep.ensure_seed(), 45)
        self.assertEqual(kep.ensure_seed(), 0)
        with venues.database() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM cards").fetchone()[0], 160
            )
            self.assertEqual(
                list(
                    map(
                        tuple,
                        db.execute("SELECT * FROM cards WHERE id >= -115 ORDER BY id"),
                    )
                ),
                old,
            )
        await self.feed(12002, BTN_LIBRARY)
        await self.press(12002, "Музыканты на стенах")
        self.assertIn("Pushead", (await self.press(12002, "Metallica")).caption)
        await self.feed(12002, kep.TRAIN)
        await self.press(12002, "Самопроверка")
        await self.press(12002, "Что означает")
        self.assertIn("Abbey Road", (await self.press(12002, "Показать")).text)

    def test_kef_catalogs(self):
        catalogs = kef_guide.CATALOGS
        self.assertEqual(
            {k: len(rows) for k, rows in catalogs.items()},
            {"tour": 7, "rooms": 3, "wine": 63, "shop": 23},
        )
        self.assertEqual(
            [len(kef_guide.select("wine", g)) for g in kef_guide.groups("wine")],
            [12, 9, 6, 7, 4, 5, 8, 5, 1, 6],
        )
        self.assertEqual(
            [d["price"] for d in catalogs["wine"]],
            [
                620,
                480,
                480,
                470,
                530,
                550,
                520,
                630,
                630,
                550,
                550,
                550,
                99000,
                61000,
                18900,
                10890,
                11140,
                8890,
                9200,
                5120,
                5150,
                3990,
                3780,
                2890,
                5680,
                4890,
                5680,
                5580,
                4990,
                6980,
                8490,
                6490,
                9600,
                6200,
                9240,
                7890,
                14800,
                17990,
                4690,
                7260,
                7220,
                4650,
                8900,
                3680,
                4700,
                12400,
                8460,
                8890,
                6490,
                3820,
                3720,
                28900,
                16800,
                4360,
                14900,
                33700,
                7820,
                627,
                690,
                550,
                690,
                710,
                590,
            ],
        )
        self.assertEqual(
            [d["price"] for d in catalogs["shop"]],
            [
                850,
                850,
                900,
                350,
                350,
                None,
                600,
                2100,
                None,
                700,
                3100,
                850,
                950,
                1600,
                1400,
                1600,
                1200,
                900,
                900,
                900,
                900,
                None,
                2900,
            ],
        )
        photos = set()
        for kind, items in catalogs.items():
            for d in items:
                if kind == "wine":
                    self.assertIn(d["dish"], kitchen.MENUS["k"])
                    self.assertTrue(d.get("photo") or d["url"].startswith("https://"))
                if kind == "shop" or "photo" in d:
                    photo = kef_guide.ROOT / "photos" / d["photo"]
                    self.assertTrue(photo.stat().st_size > 10000)
                    photos.add(photo)
                for tab in [
                    *range(len(kef_guide.TABS[kind])),
                    "quiz",
                    *([3] if kind in {"rooms", "tour"} else []),
                ]:
                    content = kef_guide.render(kind, d, tab)
                    doc = ElementTree.fromstring("<message>" + content + "</message>")
                    self.assertLessEqual(
                        len("".join(doc.itertext()).encode("utf-16-le")) // 2,
                        4096 if kind == "wine" else 1024,
                    )
        self.assertEqual(len(photos), 58)
        self.assertEqual(sum("image_source" in row for row in catalogs["wine"]), 25)
        self.assertEqual(
            sum(row.get("photo", "").startswith("archive") for row in catalogs["wine"]),
            10,
        )
        self.assertIn(23, kef_guide.select("wine", query="Gruner"))
        self.assertIn(23, kef_guide.select("wine", query="грюнер"))
        self.assertIn(20, kef_guide.select("wine", query="ризотто"))

    async def test_wine_training(self):
        uid = 12002
        await self.feed(uid, kep.TRAIN)
        result = await self.feed(uid, "рамита")
        self.assertIn("Винная карта", str(result.reply_markup))
        await self.press(uid, "Винная карта")
        red = await self.press(uid, "Cabernet")
        self.assertEqual(self.out[-2].photo.path.name, "archive1.jpg")
        self.assertIn("550 ₽", red.text)
        self.assertIn("смородина", red.text)
        self.assertIn("10 г/л", (await self.press(uid, "История")).text)
        quiz = await self.press(uid, "Самопроверка")
        self.assertNotIn("12–14", quiz.text)
        self.assertIn("12–14", (await self.press(uid, "Проверить себя")).text)
        await self.press(uid, "К списку")
        await self.press(uid, "Винная карта")
        await self.press(uid, "По бокалам")
        await self.press(uid, "Дальше")
        await self.press(uid, "Castello Banfi")
        self.assertIn("Ramita", str((await self.press(uid, "К списку")).reply_markup))
        await self.feed(uid, "gimonnet")
        card = await self.press(uid, "Pierre")
        self.assertIn("375 мл · 10 890 ₽", card.text)
        self.assertIn("крабом", (await self.press(uid, "Подача")).text)
        history = await self.press(uid, "История")
        self.assertIn("champagne-gimonnet.com", history.text)
        self.assertNotIn("Архив КЭФ", history.text)
        self.assertIn("Чист&lt;&gt;", (await self.feed(uid, "Чист<>")).text)
        await self.feed(uid, "зяблик")
        self.assertIn("Найдено · 0", self.out[-1].text)

    def test_wine_story_content(self):
        rows = kef_guide.CATALOGS["wine"]
        for field in ("house", "bottle", "guest"):
            self.assertEqual(len({d[field] for d in rows}), 63)
        for d in rows:
            text = kef_guide.render("wine", d, 0)
            for field in ("house", "bottle", "guest", "estate"):
                self.assertIn(escape(d[field]), text)
            self.assertGreater(len(d["house"]), 180)
            self.assertGreater(len(d["bottle"]), 180)
            self.assertNotIn(d["guest"], kef_guide.render("wine", d, "quiz"))
            self.assertIn(escape(d["guest"]), kef_guide.render("wine", d, 3))
            self.assertNotIn(escape(d["house"]), kef_guide.render("wine", d, 4))
        self.assertIn("пчел", rows[25]["house"])
        self.assertIn("коня", rows[6]["house"])
        self.assertIn("60% в бетоне", rows[6]["details"])
        self.assertIn("овечк", rows[23]["bottle"])
        self.assertIn(34, kef_guide.select("wine", query="Penpalo"))

    async def test_wine_full_card_without_photo(self):
        uid = 12002
        await self.feed(uid, kep.TRAIN)
        await self.press(uid, "Винная карта")
        await self.feed(uid, "ла селия")
        with patch(
            "aiogram.types.Message.answer_photo",
            new=AsyncMock(
                side_effect=TelegramBadRequest(method=None, message="bad image")
            ),
        ):
            full = await self.press(uid, "La Celia")
        self.assertIn("Бустос", full.text)
        self.assertIn("История бутылки", full.text)
        self.assertIn("Как рассказать гостю", full.text)
        self.assertTrue(full.link_preview_options.is_disabled)
        quick = await self.press(uid, "Кратко")
        self.assertNotIn("История бутылки", quick.text)
        self.assertEqual((await self.press(uid, "Вся карточка")).text, full.text)
        self.assertNotIn("sendPhoto", [r.__api_method__ for r in self.out])
        await self.feed(uid, "Маркес де Рискаль")
        plain = await self.press(uid, "Marqués")
        self.assertIn("сетк", plain.text)
        self.assertIn("сетк", (await self.press(uid, "Гостю")).text)

    async def test_kef_shop_and_tour(self):
        uid = 12002
        await self.feed(uid, kep.TRAIN)
        await self.press(uid, "Витрина")
        await self.press(uid, "Масла")
        vinegar = await self.press(uid, "Bellei")
        self.assertIn("Уточнить цену", vinegar.caption)
        self.assertEqual(vinegar.photo.path.name, "p22.jpg")
        self.assertIn(
            "сыр", (await self.press(uid, "Как предложить", photo=True)).caption
        )
        oil = await self.press(uid, "Дальше", photo=True)
        self.assertIn("2 900 ₽", oil.caption)
        self.assertEqual(oil.photo.path.name, "p23.jpg")
        await self.press(uid, "К обучению", photo=True)
        await self.press(uid, "Концепция")
        await self.press(uid, "Дом на Мойке")
        self.assertIn("Вашингтоне", (await self.press(uid, "Подробнее")).text)
        await self.press(uid, "К списку")
        await self.press(uid, "Залы")
        await self.press(uid, "Брера")
        self.assertIn("1859", (await self.press(uid, "История места")).text)
        await self.press(uid, "Дальше")
        self.assertIn("Амальфи", (await self.press(uid, "Гостю")).text)
        await self.press(uid, "Самопроверка")
        self.assertIn("сибас", (await self.press(uid, "Проверить себя")).text.lower())
        await self.press(uid, "Дальше")
        self.assertIn("Браун", (await self.press(uid, "История места")).text)

    async def test_kef_training_venue_boundary(self):
        home = await self.feed(12002, kep.TRAIN)
        other = await self.feed(12001, kep.TRAIN)
        for label in kef_guide.TITLES.values():
            self.assertNotIn(label, str(other.reply_markup))
            button = next(
                b
                for row in home.reply_markup.inline_keyboard
                for b in row
                if b.text == label
            )
            denial = await self.feed(12001, callback=button.callback_data)
            self.assertIn("актуальное", denial.text)

    def test_kitchen_materials(self):
        kep_drinks = {
            r[1]
            for r in kep.parse_cards(kep.SEED.read_bytes())
            if r[0] in ("classic", "author", "soft")
        }
        source = kitchen.ROOT.parents[1] / "library_seed_data_v2.json"
        m_drinks = {r["title"] for r in json.loads(source.read_text())["items"]}
        photos = set()
        for bar, count, drinks in (("m", 59, m_drinks), ("k", 29, kep_drinks)):
            dishes = kitchen.MENUS[bar]
            self.assertEqual(len(dishes), count)
            self.assertEqual(len(kitchen.CASES[bar]), 10)
            self.assertEqual(len({d["pitch"] for d in dishes.values()}), count)
            self.assertEqual(len({d["follow"][1] for d in dishes.values()}), count)
            for code, d in dishes.items():
                self.assertTrue(code.startswith(bar))
                self.assertEqual(bar == "k", "grams" in d)
                for key in ("pair", "zero"):
                    self.assertIn(d[key][0], drinks)
                    self.assertTrue(d[key][1])
                for view in [*kitchen.TABS, "reply"]:
                    text = kitchen.card_text(d, view)
                    doc = ElementTree.fromstring("<message>" + text + "</message>")
                    self.assertLessEqual(
                        len("".join(doc.itertext()).encode("utf-16-le")) // 2, 1024
                    )
                if "photo" in d:
                    self.assertEqual(bar, "k")
                    path = kitchen.ROOT / "photos" / d["photo"]
                    self.assertTrue(path.read_bytes().startswith(b"\xff\xd8"))
                    photos.add(path)
        self.assertEqual(len(photos), 24)
        self.assertIn("тартар", kitchen.MENUS["k"]["k18"]["ingredients"])
        self.assertNotIn("кури", kitchen.MENUS["m"]["m18"]["ingredients"])
        self.assertIn("бруснич", kitchen.MENUS["m"]["m71"]["ingredients"])
        self.assertIn("k05", kitchen.select("k", query="говядина"))
        self.assertIn("m38", kitchen.select("m", query="Cabernet Sauvignon"))

    async def test_kitchen_catalog_and_access(self):
        await self.feed(12002, BTN_LIBRARY)
        header = await self.press(12002, "Кухня")
        self.assertIn("29 блюд", header.text)
        self.assertNotIn("Смокер", str(header.reply_markup))
        blocked = await self.feed(
            12001, callback=header.reply_markup.inline_keyboard[1][0].callback_data
        )
        self.assertEqual(blocked.__api_method__, "answerCallbackQuery")
        denied = await self.feed(12002, callback="lb:food")
        self.assertIn("КЭП", denied.text)
        await self.feed(12002, BTN_LIBRARY)
        await self.press(12002, "Кухня")
        await self.press(12002, "Паста и ризотто")
        card = await self.press(12002, "Качо э пепе")
        self.assertEqual(card.photo.path.name, "k18.jpg")
        self.assertIn("180 г", card.caption)
        sale = await self.press(12002, "Как предложить", photo=True)
        self.assertEqual(sale.__api_method__, "editMessageCaption")
        self.assertIn("сырое мясо", sale.caption)
        pair = await self.press(12002, "Пейринги", photo=True)
        self.assertIn("House of the Rising Sun", pair.caption)
        self.assertIn("Без алкоголя", pair.caption)
        check = await self.press(12002, "Состав", photo=True)
        self.assertIn("Сырая говядина", check.caption)
        next_dish = await self.press(12002, "Следующее блюдо", photo=True)
        self.assertIn("Грибное ризотто", next_dish.text)
        await self.feed(12001, BTN_LIBRARY)
        header = await self.press(12001, "Кухня")
        self.assertIn("59 блюд", header.text)
        self.assertNotIn("Брускетты", str(header.reply_markup))
        await self.press(12001, "Найти блюдо")
        missing = await self.feed(12001, "антипасти")
        self.assertIn("Ничего", missing.text)
        await self.feed(12001, "ребра")
        ribs = await self.press(12001, "ореховой настойке")
        self.assertIn("чернослив", ribs.text)
        self.assertIn("коул-слоу", (await self.press(12001, "Состав")).text)
        self.assertIn("Поиск", (await self.press(12001, "К списку")).text)
        await self.press(12001, "Кухня")
        self.assertIn(
            "lb:food", str((await self.press(12001, "В библиотеку")).reply_markup)
        )
        await self.press(12001, "Кухня")
        await self.press(12001, "Найти блюдо")
        await self.feed(12001, callback="lb:h")
        self.assertNotIn("food_search", venues.view(12001)[1])

    async def test_kitchen_training(self):
        for uid, group, title in [
            (12001, "Десерты", "Меренговый"),
            (12002, "Паста и ризотто", "Карбонара"),
        ]:
            await self.feed(uid, kep.TRAIN)
            if uid == 12002:
                await self.press(uid, "Обучение по кухне")
            await self.press(uid, "Тренировка по блюдам")
            await self.press(uid, group)
            prompt = await self.press(uid, title)
            self.assertIn("вслух", prompt.text)
            self.assertNotIn("Если попали во вкус", prompt.text)
            answer = await self.press(uid, "Проверить себя")
            self.assertIn(
                "Пример ответа", getattr(answer, "text", None) or answer.caption
            )
        await self.feed(12001, BTN_LIBRARY)
        await self.press(12001, "Обучение по кухне")
        await self.press(12001, "Проверка")
        for i in range(10):
            _, state = venues.view(12001)
            case = kitchen.CASES["m"][state["deck"][0]]
            response = await self.press(
                12001, case["answer"] if i else case["others"][0]
            )
            self.assertIn(case["why"], response.text)
            result = await self.press(
                12001, "Следующий заказ" if i < 9 else "Мой результат"
            )
        self.assertIn("9 из 10", result.text)
        await self.press(12001, "Повторить ошибки")
        _, state = venues.view(12001)
        self.assertEqual(len(state["deck"]), 1)
        await self.press(12001, kitchen.CASES["m"][state["deck"][0]]["answer"])
        self.assertIn("1 из 1", (await self.press(12001, "Мой результат")).text)

    def test_gallery_coverage(self):
        kep.ensure_seed()
        with venues.database() as db:
            rows = db.execute("SELECT * FROM cards WHERE section='walls'").fetchall()
        self.assertEqual(
            {r["title"] for r in rows}, walls.GALLERY.keys() | walls.GUIDES.keys()
        )
        paths = set()
        urls = set()
        for row in rows:
            book = walls.handbook(row)
            ElementTree.fromstring("<message>" + book + "</message>")
            self.assertLess(len(book), 4096)
            item = walls.entry(row)
            if not item:
                continue
            path = walls.PHOTOS / item["photo"]
            self.assertTrue(path.read_bytes().startswith(b"\xff\xd8"))
            paths.add(path)
            views = ["wall", "listen"]
            for i, portrait in enumerate(item["portraits"]):
                self.assertTrue(portrait["page"].startswith("https://"))
                self.assertTrue(portrait["image"].startswith("https://"))
                urls.add(portrait["image"])
                views.append(f"artist{i}")
            for view in views:
                caption = walls.caption(item, view)
                doc = ElementTree.fromstring("<message>" + caption + "</message>")
                self.assertLessEqual(
                    len("".join(doc.itertext()).encode("utf-16-le")) // 2, 1024
                )
        self.assertEqual(len(paths), 10)
        self.assertEqual(len(urls), 12)

    async def test_wall_gallery_navigation(self):
        uid = 12002
        kep.ensure_seed()
        await self.feed(uid, BTN_LIBRARY)
        listing = await self.press(uid, "Музыканты на стенах")
        labels = [r[0].text for r in listing.reply_markup.inline_keyboard]
        self.assertTrue(labels[0].startswith("01  Metallica"))
        self.assertIn("Элис Купер", labels[9])
        wall = await self.press(uid, "Ринго Старр и Джон")
        self.assertEqual(wall.photo.path.name, "starr-lennon.jpg")
        self.assertIn("<blockquote>", wall.caption)
        self.assertIn("<b>Короткая история</b>", wall.caption)
        with patch.object(
            walls, "portrait_file", return_value=BufferedInputFile(b"image", "test.jpg")
        ) as download:
            ringo = await self.press(uid, "📷 Ринго", photo=True)
            self.assertEqual(ringo.__api_method__, "editMessageMedia")
            self.assertIn("Michael Ochs", ringo.media.caption)
            lennon = await self.press(uid, "📷 Джон", photo=True)
            self.assertIn("Chris Walter", lennon.media.caption)
            self.assertEqual(download.call_count, 2)
        original = await self.press(uid, "На стене", photo=True)
        self.assertEqual(original.media.media.path.name, "starr-lennon.jpg")
        tracks = await self.press(uid, "Что послушать", photo=True)
        self.assertEqual(tracks.__api_method__, "editMessageCaption")
        self.assertIn("Octopus’s Garden", tracks.caption)
        george = await self.press(uid, "Дальше", photo=True)
        self.assertEqual(george.media.media.path.name, "george-harrison.jpg")
        book = await self.press(uid, "Из барбука", photo=True)
        self.assertIn("While My Guitar Gently Weeps", book.text)
        self.assertIn("<b>Гостю</b>", book.text)
        await self.press(uid, "К списку")
        guide = await self.press(uid, "Как говорить с гостем")
        self.assertIn("<b>Первые 15–30 секунд</b>", guide.text)

    async def test_wall_gallery_search_and_photo_fallback(self):
        uid = 12002
        kep.ensure_seed()
        await self.feed(uid, BTN_LIBRARY)
        await self.feed(uid, "круглые очки")
        first = await self.press(uid, "Джон Леннон · Круглые очки")
        self.assertEqual(first.photo.path.name, "john-lennon.jpg")
        with patch.object(walls, "portrait_file", side_effect=OSError):
            fallback = await self.press(uid, "📷 Джон", photo=True)
        self.assertTrue(fallback.media.media.startswith("https://"))
        self.assertIn("biography.com", fallback.media.caption)
        results = await self.press(uid, "К списку", photo=True)
        self.assertIn("Найдено", results.text)
        self.assertIn("Круглые очки", str(results.reply_markup))

    def test_upgrade_with_existing_content(self):
        rows = kep.parse_cards(kep.SEED.read_bytes())
        kep.replace_pack(rows)
        self.assertEqual(kep.ensure_seed(), 0)
        with venues.database() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM cards").fetchone()[0], 160
            )

    def test_seed_respects_edits(self):
        rows = kep.parse_cards(kep.SEED.read_bytes())
        section, title, _ = rows[0]
        with venues.database() as db:
            db.execute(
                "INSERT INTO cards(section,title,body) VALUES(?,?,?)",
                (section, title, "Ручная правка"),
            )
        self.assertEqual(kep.ensure_seed(), len(rows) - 1)
        kep.replace_pack(kep.parse_cards(json.dumps(PACK)))
        self.assertEqual(kep.ensure_seed(), 0)
        with venues.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM cards").fetchone()[0], 4)
            self.assertEqual(
                db.execute("SELECT body FROM cards WHERE id>0").fetchone()[0],
                "Ручная правка",
            )

    def test_all_cocktail_views(self):
        kep.ensure_seed()
        with venues.database() as db:
            rows = db.execute("SELECT * FROM cards").fetchall()
        stories = {r["title"].casefold(): r for r in rows if r["section"] == "stories"}
        photos = set()
        for row in rows:
            if row["section"] not in ("author", "classic"):
                continue
            story = stories.get(row["title"].casefold())
            views = cocktail_views(row, story)
            self.assertEqual(set(views), set(TABS), row["title"])
            if row["section"] == "author":
                self.assertEqual(views, cocktail_views(story, row))
                path = photo_path(row["title"])
                self.assertTrue(path.is_file())
                photos.add(path)
            for view in views.values():
                doc = ElementTree.fromstring("<root>" + view + "</root>")
                self.assertLessEqual(
                    len("".join(doc.itertext()).encode("utf-16-le")) // 2,
                    1024 if story else 4096,
                )
            for item in row["body"].split("\n\n")[1].splitlines():
                amount = item.rpartition(" — ")[-1]
                self.assertIn(f"<b>{amount}</b>", views["recipe"])
        self.assertEqual(len(photos), 8)

    def test_all_classic_photo_references(self):
        rows = [
            r
            for r in json.loads(kep.SEED.read_bytes())["cards"]
            if r["section"] == "classic"
        ]
        manifest = classic_photos.PHOTOS
        self.assertEqual(set(manifest), {r["title"] for r in rows})
        self.assertEqual(len({p["image"] for p in manifest.values()}), 82)
        for row in rows:
            photo = manifest[row["title"]]
            self.assertTrue(photo["image"].startswith("https://"))
            self.assertTrue(photo["page"].startswith("https://"))
            caption = classic_photos.caption(row, photo["source"])
            ElementTree.fromstring("<message>" + caption + "</message>")
            self.assertLessEqual(len(caption.encode("utf-16-le")) // 2, 1024)
            for label in ("Бокал:", "Лёд:", "Украшение:"):
                self.assertIn(label, caption, row["title"])

    async def test_photo_cache_and_unavailable_source(self):
        row = {"title": "Negroni", "body": "Бокал: Рокс"}
        sent = SimpleNamespace(photo=[SimpleNamespace(file_id="file-1")])
        message = SimpleNamespace(bot=bot, answer_photo=AsyncMock(return_value=sent))
        self.assertEqual(await classic_photos.send_reference(message, row), "")
        await classic_photos.send_reference(message, row)
        self.assertEqual(message.answer_photo.call_args.args[0], "file-1")
        message.answer_photo.side_effect = TelegramBadRequest(
            method=None, message="bad file"
        )
        with patch.object(classic_photos, "download_photo", side_effect=OSError):
            fallback = await classic_photos.send_reference(message, row)
        self.assertIn(classic_photos.PHOTOS["Negroni"]["page"], fallback)

    def reference_photos(self):
        return [m for m in self.out if m.__api_method__ == "sendPhoto"]

    async def test_classic_library_and_practice(self):
        kep.ensure_seed()
        await self.feed(12002, BTN_LIBRARY)
        await self.press(12002, "Классические коктейли · 82")
        article = await self.press(12002, "Negroni")
        [reference] = self.reference_photos()
        self.assertEqual(reference.photo, classic_photos.PHOTOS["Negroni"]["image"])
        self.assertIn("Бокал: Рокс", reference.caption)
        self.assertIn("Drinkoteket", reference.caption)
        self.assertIn("Флоренция", article.text)
        self.assertNotIn("30 мл", article.text)
        recipe = await self.press(12002, "ТТК")
        self.assertEqual(self.reference_photos(), [])
        self.assertEqual(recipe.parse_mode, "HTML")
        self.assertEqual(recipe.text.count("<b>30 мл</b>"), 3)
        self.assertNotIn("Флоренция", recipe.text)
        self.assertIn("Аромат", (await self.press(12002, "Вкус")).text)
        self.assertIn(
            "Фраза для гостя", (await self.press(12002, "Как предложить")).text
        )
        await self.press(12002, "К списку")
        await self.press(12002, "По семействам")
        await self.press(12002, "Аперитивы")
        self.assertIn("Флоренция", (await self.press(12002, "Negroni")).text)
        await self.feed(12002, kep.TRAIN)
        await self.press(12002, "тренировка")
        question = await self.press(12002, "Negroni")
        self.assertNotIn("Campari", question.text)
        self.assertEqual(self.reference_photos(), [])
        self.assertIn("Campari", (await self.press(12002, "Проверить")).text)
        self.assertEqual(len(self.reference_photos()), 1)
        self.assertIn("Americano", (await self.press(12002, "Следующий")).text)
        self.assertEqual(self.reference_photos(), [])
        await self.press(12002, "Проверить")
        self.assertIn("Americano", self.reference_photos()[0].caption)

    async def test_author_photo_and_tabs(self):
        kep.ensure_seed()
        await self.feed(12002, BTN_TTK)
        await self.press(12002, "Авторские")
        photo = await self.press(12002, "California Aperitivo")
        self.assertEqual(photo.photo.path.name, "california-aperitivo.png")
        self.assertIn("Состав", photo.caption)
        history = await self.press(12002, "История", photo=True)
        self.assertIn("Beach Boys", history.caption)
        self.assertEqual(history.__api_method__, "editMessageCaption")
        await self.feed(12002, BTN_LIBRARY)
        await self.press(12002, "Коктейли и музыка")
        self.assertIn("Beach Boys", (await self.press(12002, "CALIFORNIA")).caption)

    async def test_specials_one_button_per_sheet(self):
        uid = 12002
        issues = list(reversed(specials.SEED.values()))
        expected = [[specials.title(d)] for d in issues]
        for entry in (BTN_TTK, BTN_LIBRARY, kep.TRAIN):
            await self.feed(uid, entry)
            listing = await self.press(uid, specials.BUTTON)
            self.assertEqual(
                [[b.text for b in row] for row in listing.reply_markup.inline_keyboard],
                expected,
            )
        for issue in issues:
            overview = await self.press(uid, issue["title"])
            self.assertLessEqual(len(overview.text), 4096)
            rendered = "".join(
                ElementTree.fromstring(
                    "<message>" + overview.text + "</message>"
                ).itertext()
            )
            for label, value in issue["context"]:
                self.assertIn(label, rendered)
                self.assertIn(value, rendered)
            for drink in issue["drinks"]:
                self.assertIn(drink["name"], rendered)
            speech = await self.press(uid, "Как рассказать гостю")
            self.assertIn(issue["speech"][0][0], speech.text)
            await self.press(uid, "К сету")
            await self.press(uid, "Все выпуски")

    async def test_sets_and_doses(self):
        uid = 12002
        self.assertNotIn(
            specials.BUTTON, str((await self.feed(12001, "/menu")).reply_markup)
        )
        message = await self.feed(uid, specials.BUTTON)
        self.assertEqual(len(message.reply_markup.inline_keyboard), 4)
        message = await self.press(uid, "Little Italy")
        self.assertIn("Vol. 04 · Little Italy", message.text)
        self.assertNotIn("Загрузить", str(message.reply_markup))
        a = await self.press(uid, "Garibaldi")
        self.assertIn("20 мл", a.text)
        full = await self.press(uid, "Полная порция")
        self.assertIn("40 мл", full.text)
        second = await self.press(uid, "Следующий")
        self.assertIn("71,25 мл", second.text)
        await self.press(uid, "К сету")
        await self.press(uid, "Рассчитать")
        self.assertIn("целое", (await self.feed(uid, "-1")).text)
        plan = await self.feed(uid, "10")
        self.assertIn("112,5 мл", plan.text)
        self.assertIn("10 шт.", plan.text)
        await self.feed(uid, BTN_TTK)
        await self.feed(uid, "гарибальди")
        self.assertIn("Спешл недели", (await self.press(uid, "сет 04")).text)
        await self.press(uid, "К сету")
        await self.press(uid, "Все выпуски")
        archive = await self.press(uid, "Enrosadira")
        self.assertIn("Архив", archive.text)
        self.assertNotIn("Сделать спешлом", str(archive.reply_markup))

    async def test_main_menu_recipe_links_to_set(self):
        kep.ensure_seed()
        await self.feed(12002, BTN_TTK)
        results = await self.feed(12002, "Garibaldi")
        key = next(
            b.callback_data
            for row in results.reply_markup.inline_keyboard
            for b in row
            if b.text == "Garibaldi"
        )
        regular = await self.feed(12002, callback=key)
        self.assertIn("40 мл", regular.text)
        mini = await self.press(12002, "Спешл недели · мини")
        self.assertIn("20 мл", mini.text)
        self.assertIn("Little Italy", mini.text)

    async def test_set_import(self):
        from io import BytesIO

        from openpyxl import Workbook

        book = Workbook()
        sheet = book.active
        sheet["A1"] = "VOL. 05 — Новая неделя"
        sheet["A5"] = "01 / История"
        sheet.append(["Идея", "Порядок подачи"])
        for i in range(3):
            sheet.append([f"TRACK 0{i + 1} — Тест {i}"])
            sheet.append(["История", "Брифинг"])
            sheet.append(["Ингредиент", "Полная порция", "Мини-порция", "План", "Ед."])
            sheet.append(["Сок", 60, 30, 300, "мл"])
            sheet.append(["Жидкая закладка", 60, 30, 300, "мл"])
            sheet.append(["Приготовление", "Смешать"])
        sheet.append(["03 / Смена"])
        sheet.append(["До открытия", "Подготовить станцию"])
        buf = BytesIO()
        book.save(buf)
        self.upload = buf.getvalue()
        await self.feed(OWNER, "/switch")
        await self.press(OWNER, "КЭП")
        await self.feed(OWNER, doc="manual.xlsx")
        await self.press(OWNER, "Vol. 05")
        self.assertEqual(specials.catalog()[1], 4)
        await self.press(OWNER, "Да, опубликовать")
        updated = await self.feed(12002, specials.BUTTON)
        self.assertEqual(len(updated.reply_markup.inline_keyboard), 5)
        self.assertIn("Vol. 05", updated.reply_markup.inline_keyboard[0][0].text)
        self.assertFalse(specials.publish(1, 0))
        self.upload = b"invalid"
        error = await self.feed(OWNER, doc="bad.xlsx")
        self.assertIn("База не изменена", error.text)
        self.assertEqual(specials.catalog()[1], 5)
        await self.feed(OWNER, specials.BUTTON)
        await self.press(OWNER, "La Dolce Vita")
        await self.press(OWNER, "Сделать спешлом")
        await self.press(OWNER, "Да, опубликовать")
        self.assertEqual(specials.catalog()[1], 1)

    async def test_whole_series(self):
        class Capture:
            async def show(self, text, buttons, **kwargs):
                self.text = text

        ui = Capture()
        for issue in specials.SEED.values():
            for i, drink in enumerate(issue["drinks"]):
                for topic in specials.VIEWS:
                    await specials.detail(ui, issue, 4, topic, i, 0)
                    self.assertLess(len(ui.text), 4096)
                    ElementTree.fromstring("<message>" + ui.text + "</message>")
                    self.assertNotIn("не заполнен", ui.text)
            for topic in specials.TOPICS:
                await specials.detail(ui, issue, 4, topic, 0, 0)
                self.assertLess(len(ui.text), 4096)
                ElementTree.fromstring("<message>" + ui.text + "</message>")

    async def test_isolation(self):
        old = await self.feed(12001, "/start")
        self.assertIn(BTN_INVENTORY, str(old.reply_markup))
        self.assertNotIn(venues.SWITCH, str(old.reply_markup))
        self.assertIsNone(await self.feed(OWNER, "/bars", group=True))
        for text in [
            "/start",
            BTN_INVENTORY,
            "/staff_add 987654",
            "/admin_import_ttk",
            "/bars",
        ]:
            answer = await self.feed(12002, text)
            self.assertNotIn(BTN_INVENTORY, str(answer.reply_markup))
            self.assertNotIn(venues.SWITCH, str(answer.reply_markup))
            self.assertIn("КЭП", answer.text)
        for key in ["inv:old:export", "lb:h", "tk:h", "switch_yes:opening"]:
            self.assertIn("КЭП", (await self.feed(12002, callback=key)).text)
        self.assertNotIn("12002", await storage.load_sessions())

    async def test_join_transfer_block(self):
        await self.feed(OWNER, "/bars")
        await self.press(OWNER, "PIN · КЭП")
        answer = await self.press(OWNER, "Да, продолжить")
        pin = re.search(r"\b[0-9]{8}\b", answer.text)[0]
        self.assertNotIn(pin, venues.DB.read_bytes().decode(errors="ignore"))
        self.assertIn("PIN", (await self.feed(12003, "/start")).text)
        self.assertIn("КЭП", (await self.feed(12003, pin)).text)
        await self.feed(OWNER, "/bars")
        await self.press(OWNER, "Сотрудники КЭП")
        await self.press(OWNER, "12003")
        await self.press(OWNER, "МЧА")
        await self.press(OWNER, "Подтвердить")
        self.assertIn(
            BTN_INVENTORY, str((await self.feed(12003, "/menu")).reply_markup)
        )
        await self.feed(OWNER, "/staff_remove 12003")
        self.assertIn("отозван", (await self.feed(12003, pin)).text)
        self.assertIn("отозван", (await self.feed(12003, "/menu")).text)

    async def test_checks(self):
        await self.feed(12002, BTN_OPENING)
        stale = self.out[-1].reply_markup.inline_keyboard[0][0].callback_data
        done = await self.press(12002, "Открыть смену")
        self.assertIn("1 из", done.text)
        self.assertIn("актуальное", (await self.feed(12002, callback=stale)).text)
        self.assertIn("1 из", (await self.feed(12002, BTN_OPENING)).text)
        await self.press(12002, "заново")
        self.assertIn("0 из", (await self.press(12002, "Да, начать")).text)

    async def test_import(self):
        await self.feed(OWNER, "/switch")
        await self.press(OWNER, "КЭП")
        await self.feed(OWNER, doc=True)
        self.assertIn("3", (await self.press(OWNER, "Загрузить")).text)
        await self.feed(12002, BTN_LIBRARY)
        await self.feed(12002, "портрет")
        self.assertIn("История", (await self.press(12002, "Портрет")).text)
        await self.feed(12002, BTN_TTK)
        await self.press(12002, "Классические")
        self.assertIn("Состав", (await self.press(12002, "Лимонад")).text)
        await self.feed(12002, kep.TRAIN)
        await self.press(12002, "Самопроверка")
        self.assertNotIn("Ответ", (await self.press(12002, "Вопрос")).text)
        self.assertIn("Ответ", (await self.press(12002, "Показать")).text)
        await self.feed(OWNER, "/switch")
        self.assertIn(BTN_INVENTORY, str((await self.press(OWNER, "МЧА")).reply_markup))

    async def test_pin_rotation_and_limit(self):
        pin = await venues.rotate("k")
        other = await venues.rotate("k")
        self.assertNotEqual(pin, other)
        self.assertIn("не принят", (await self.feed(12007, pin)).text)
        for _ in range(4):
            await self.feed(12007, pin)
        self.assertIn("не принят", (await self.feed(12007, other)).text)
        self.assertIn("КЭП", (await self.feed(12008, other)).text)

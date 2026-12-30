import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aiogram.types import Update

os.environ.setdefault("BOT_TOKEN", "1:dummy")
os.environ.setdefault("ADMIN_GROUP_CHAT_ID", "-1")

from bot import storage, venues
from bot.config import ADMIN_USER_IDS
from bot.content import BTN_INVENTORY, BTN_LIBRARY, BTN_OPENING, BTN_TTK
from bot.handlers import kep
from bot.main import bot, dp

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

        async def download(bot, file, destination, **kwargs):
            destination.write(json.dumps(PACK).encode())

        self.enterContext(patch.object(type(bot), "__call__", send))
        self.enterContext(patch.object(type(bot), "download", download))

    async def asyncTearDown(self):
        await storage.flush_sessions()

    async def feed(self, uid, text=None, callback=None, doc=False, group=False):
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
                "file_name": "KEP.json",
                "file_id": "doc",
                "file_unique_id": "d",
                "file_size": 500,
            }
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

    async def press(self, uid, title):
        button = next(
            b
            for row in self.out[-1].reply_markup.inline_keyboard
            for b in row
            if title in b.text
        )
        return await self.feed(uid, callback=button.callback_data)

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
        self.assertIn("Pushead", (await self.press(12002, "METALLICA")).text)
        await self.feed(12002, kep.TRAIN)
        await self.press(12002, "Самопроверка")
        await self.press(12002, "Что означает")
        self.assertIn("Abbey Road", (await self.press(12002, "Показать")).text)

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

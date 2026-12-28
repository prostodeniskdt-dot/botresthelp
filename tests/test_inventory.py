import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from openpyxl import load_workbook

os.environ.setdefault("BOT_TOKEN", "1:dummy")
os.environ.setdefault("ADMIN_GROUP_CHAT_ID", "-1")

from bot import inventory_store as db
from bot.content import BTN_INVENTORY
from bot.handlers import inventory as ui
from bot.handlers.text_flows import on_text
from bot.inventory import (
    ITEMS,
    SCALE,
    excel,
    quantity,
    reports,
    search,
    split_line,
    totals,
)


class TestInventory(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.object(db, "DB", Path(folder.name) / "test.sqlite"))
        self.session = {"flow": "idle"}
        self.user = SimpleNamespace(id=12)
        self.m = SimpleNamespace(
            answer=AsyncMock(), from_user=self.user, chat=self.user, bot=AsyncMock()
        )

    async def press(self, key):
        s = self.session["inv"]
        self.assertIn(key, s["buttons"])
        c = SimpleNamespace(
            message=self.m,
            from_user=self.user,
            answer=AsyncMock(),
            data="inv:" + s["token"] + ":" + key,
        )
        await ui.action(c, self.session)
        return c

    async def send(self, text):
        self.m.text = text
        await on_text(self.m, self.session)

    def test_catalogue(self):
        self.assertEqual(len(ITEMS), 274)
        for k, p in ITEMS.items():
            self.assertEqual(search(p.name), (True, [k]))
            self.assertIsNone(split_line(p.name)[1])
        for q in ["мартини бианко", "мартини крамбери", "мартини", "фееро"]:
            ok, matches = search(q)
            self.assertFalse(ok)
            self.assertIn("9710527", matches)
        self.assertEqual(search("Martini Fiero"), (True, ["9710527"]))
        self.assertEqual(search("ягер"), (True, ["01008"]))

    def test_units(self):
        for text, unit, n in [
            ("два с половиной литра", "л", 2500000),
            ("один и шесть литра", "л", 1600000),
            ("2 бутылки по 0,7", "л", 1400000),
            ("250 грамм", "кг", 250000),
            ("2 шт", "шт", 2000000),
            ("500мл", "л", 500000),
            ("0", "порц", 0),
        ]:
            self.assertEqual(quantity(text, unit), n)
        for text, unit in [
            ("-1", "л"),
            ("1.2", "шт"),
            ("12 г", "л"),
            ("2 бутылки", "л"),
            ("nan", "кг"),
        ]:
            with self.assertRaises(ValueError):
                quantity(text, unit)

    def test_concurrent(self):
        def write(i):
            db.change(1, str(i), add=[(i, i % 2, "9710527", SCALE)])

        with ThreadPoolExecutor(5) as pool:
            list(pool.map(write, range(20)))
        self.assertEqual(totals(db.snapshot()[2])["9710527"][:2], [10 * SCALE] * 2)
        with self.assertRaises(db.Stale):
            write(0)
        with self.assertRaises(db.Stale):
            db.change(1, "bad", reset=19)
        db.change(1, "ok", reset=20)
        with self.assertRaises(db.Stale):
            write(21)
        self.assertEqual(db.snapshot(), (2, 21, []))

    def test_form(self):
        data = {
            "9710527": [1500000, 2500000, None, None, None, None],
            "970488": [0, None, None, None, None, None],
        }
        book = load_workbook(BytesIO(excel(data, "02.01.2027")))
        for k, p in ITEMS.items():
            self.assertEqual(
                book[p.sheet].cell(p.row, 7).value, {"9710527": 4, "970488": 0}.get(k)
            )
        self.assertEqual(book.worksheets[0]["B4"].value, "02.01.2027")
        self.assertEqual(book.worksheets[2].max_row, 275)
        self.assertNotIn("Апероль сироп ПФ (л)", reports(data, True))
        self.assertIn("КОФЕ В ЗЕРНАХ (кг)", reports(data, True))

    async def test_dialog(self):
        await self.send(BTN_INVENTORY)
        await self.press("locations")
        await self.press("loc1")
        await self.send("мартини крамбери")
        await self.press("pick9710527")
        await self.send("1,5")
        await self.send("Мартини Фиеро 2,5\nКофе 250 г\nВода бутылка 0")
        self.assertEqual(len(db.snapshot()[2]), 1)
        old = await self.press("save")
        await ui.action(old, self.session)
        data = totals(db.snapshot()[2])
        self.assertEqual(data["9710527"][1], 4 * SCALE)
        self.assertEqual(data["00802"][1], 250000)
        await self.press("undo")
        await self.press("delete")
        await self.press("mine0")
        await self.press("row3")
        await self.press("edit")
        await self.send("300 г")
        self.assertEqual(totals(db.snapshot()[2])["00802"][1], 300000)
        with patch.object(ui, "OWNER", 42):
            await self.press("export")
        self.assertEqual(self.m.bot.send_document.await_count, 2)
        for call in self.m.bot.send_message.await_args_list:
            self.assertLess(len(call.args[1]), 4096)
        await self.press("reset")
        db.change(1, "other", add=[(2, 0, "9710527", 1)])
        await self.press("clear")
        self.assertTrue(db.snapshot()[2])
        await self.press("reset")
        await self.press("clear")
        self.assertFalse(db.snapshot()[2])

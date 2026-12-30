"""Access list shared by both venues. Existing entries without venue belong to МЧА."""

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager

from bot import storage
from bot.config import ADMIN_USER_IDS, ALLOWED_USERS_PATH, DATA_DIR

BARS = {"m": "МЧА", "k": "КЭП"}
SWITCH = "🏢 Сменить заведение"
MANAGE = "⚙️ Управление доступом"
DB = DATA_DIR / "venues.sqlite3"
_lock = asyncio.Lock()


@contextmanager
def database():
    DB.parent.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(DB)) as db, db:
        db.row_factory = sqlite3.Row
        if not db.execute("PRAGMA user_version").fetchone()[0]:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS pins(bar TEXT PRIMARY KEY, salt BLOB, digest BLOB);
            CREATE TABLE IF NOT EXISTS failures(uid INTEGER, at INTEGER);
            CREATE TABLE IF NOT EXISTS views(uid INTEGER PRIMARY KEY, active TEXT, state TEXT);
            CREATE TABLE IF NOT EXISTS checks(uid INTEGER, kind TEXT, marked TEXT, PRIMARY KEY(uid,kind));
            CREATE TABLE IF NOT EXISTS cards(id INTEGER PRIMARY KEY AUTOINCREMENT, section TEXT, title TEXT, body TEXT, photo TEXT);
            PRAGMA user_version=1;
            """)
        yield db


def view(uid):
    with database() as db:
        row = db.execute(
            "SELECT active,state FROM views WHERE uid=?", (uid,)
        ).fetchone()
        return (row["active"], json.loads(row["state"])) if row else ("m", {})


def remember(uid, active, state):
    with database() as db:
        db.execute(
            "INSERT OR REPLACE INTO views VALUES(?,?,?)",
            (uid, active, json.dumps(state)),
        )


def digest(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, 600000)


def match(pin):
    with database() as db:
        rows = db.execute("SELECT * FROM pins").fetchall()
    return next(
        (
            r["bar"]
            for r in rows
            if hmac.compare_digest(digest(pin, r["salt"]), r["digest"])
        ),
        None,
    )


async def rotate(bar):
    async with _lock:
        pin = f"{secrets.randbelow(10**8):08d}"
        while await asyncio.to_thread(match, pin):
            pin = f"{secrets.randbelow(10**8):08d}"
        salt = secrets.token_bytes(16)
        encoded = await asyncio.to_thread(digest, pin, salt)
        with database() as db:
            db.execute(
                "INSERT OR REPLACE INTO pins VALUES(?,?,?)", (bar, salt, encoded)
            )
        return pin


async def disable(bar):
    async with _lock:
        with database() as db:
            db.execute("DELETE FROM pins WHERE bar=?", (bar,))


def limited(uid):
    now = int(time.time())
    with database() as db:
        db.execute("DELETE FROM failures WHERE at<=?", (now - 900,))
        count, personal = db.execute(
            "SELECT count(*),sum(uid=?) FROM failures", (uid,)
        ).fetchone()
        if count >= 150 or (personal or 0) >= 5:
            return True
        db.execute("INSERT INTO failures VALUES(?,?)", (uid, now))
    return False


def handle(name):
    return (name or "").strip().lstrip("@").lower()


def find(users, uid, username=None):
    if uid:
        for u in users:
            if str(u.get("user_id")) == str(uid):
                return u
    if username:
        return next(
            (
                u
                for u in users
                if not u.get("user_id")
                and handle(u.get("username")) == handle(username)
            ),
            None,
        )
    return None


async def save(users):
    await storage._atomic_write(
        ALLOWED_USERS_PATH, json.dumps({"users": users}, ensure_ascii=False, indent=2)
    )
    storage.invalidate_allowed_users_cache()


def current_users():
    # Don't replace a damaged roster with a new one during enrollment.
    storage.ensure_data_dir()
    return json.loads(ALLOWED_USERS_PATH.read_text(encoding="utf-8"))["users"]


async def resolve(user, pin=None):
    """Bind username invitations once. An explicit ID (even blocked) takes precedence."""
    users = await storage.load_allowed_users()
    entry = find(users, user.id, user.username)
    if entry and entry.get("user_id"):
        return entry
    if not entry and not pin:
        return None
    async with _lock:
        users = current_users()
        entry = find(users, user.id, user.username)
        if not entry:
            if not pin or limited(user.id):
                return None
            bar = await asyncio.to_thread(match, pin)
            if not bar:
                return None
            entry = {"venue": bar, "name": user.full_name}
            users.append(entry)
        if not entry.get("user_id"):
            entry.update(user_id=user.id, username=user.username)
            await save(users)
        return entry


def label(entry):
    name = entry.get("name") or entry.get("username") or "Сотрудник"
    return f"{' '.join(str(name).split())[:42]} · {entry.get('user_id') or '@' + entry['username']}"


async def change_member(target, bar, *, adding=False, expected=None, username=None):
    """Only explicit admin actions can restore a revoked account."""
    if bar not in (*BARS, "blocked"):
        raise ValueError
    uid = int(target) if re.fullmatch(r"[1-9][0-9]{0,15}", target) else None
    if not uid and not re.fullmatch(r"@[A-Za-z0-9_]{3,32}", target):
        return "Укажите Telegram ID или @username."
    async with _lock:
        users = current_users()
        entry = find(users, uid, None if uid else target)
        if not uid and not entry:
            entry = next(
                (u for u in users if handle(u.get("username")) == handle(target)), None
            )
        if uid in ADMIN_USER_IDS or (
            entry and int(entry.get("user_id") or 0) in ADMIN_USER_IDS
        ):
            return "Права администратора задаются в настройках сервера."
        if expected is not None and (
            not entry or entry.get("version", "0") != expected
        ):
            return "Запись изменилась. Откройте список заново."
        if adding:
            if entry and entry.get("venue") != "blocked":
                return "Уже есть в списке. Для перевода откройте /bars."
            if not entry:
                entry = {
                    "user_id": uid,
                    "username": handle(username if uid else target),
                }
                users.append(entry)
        if not entry:
            return "Сотрудник не найден."
        if bar == "blocked" and not entry.get("user_id"):
            users.remove(entry)
        else:
            entry.update(venue=bar, version=secrets.token_hex(4))
        await save(users)
        if entry.get("user_id"):
            with database() as db:
                for table in ("views", "checks"):
                    db.execute(f"DELETE FROM {table} WHERE uid=?", (entry["user_id"],))
        return (
            ("Доступ отозван" if bar == "blocked" else f"Доступ в {BARS[bar]} открыт")
            + " · "
            + label(entry)
        )

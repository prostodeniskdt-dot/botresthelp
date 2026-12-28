"""One shared count. Writers check the round and any displayed revision under lock."""

import sqlite3
from contextlib import closing, contextmanager

from bot.config import DATA_DIR

DB = DATA_DIR / "inventory.sqlite3"


class Stale(Exception):
    pass


@contextmanager
def transaction():
    DB.parent.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(DB)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS counter(id INTEGER PRIMARY KEY, round INTEGER, rev INTEGER)"
        )
        db.execute("INSERT OR IGNORE INTO counter VALUES(1,1,0)")
        db.execute("""CREATE TABLE IF NOT EXISTS entries(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user INTEGER, place INTEGER,
            code TEXT, amount INTEGER, version INTEGER DEFAULT 0)""")
        db.execute("CREATE TABLE IF NOT EXISTS receipts(token TEXT PRIMARY KEY)")
        yield db


def state(db):
    return tuple(db.execute("SELECT round,rev FROM counter").fetchone())


def snapshot():
    with transaction() as db:
        return (
            *state(db),
            db.execute("SELECT * FROM entries ORDER BY id DESC").fetchall(),
        )


def change(round_id, token, *, add=None, edit=None, reset=None):
    with transaction() as db:
        current, rev = state(db)
        if (
            current != round_id
            or not db.execute(
                "INSERT OR IGNORE INTO receipts VALUES(?)", (token,)
            ).rowcount
        ):
            raise Stale
        if reset is not None:
            if reset != rev:
                raise Stale
            db.execute("DELETE FROM entries")
            db.execute("DELETE FROM receipts")
            db.execute("UPDATE counter SET round=round+1")
        elif edit is not None:
            key, version, value = edit
            query = (
                "DELETE FROM entries"
                if value is None
                else "UPDATE entries SET amount=:value, version=version+1"
            )
            if not db.execute(
                query + " WHERE id=:key AND version=:version",
                {"key": key, "version": version, "value": value},
            ).rowcount:
                raise Stale
        elif add:
            db.executemany(
                "INSERT INTO entries(user,place,code,amount) VALUES(?,?,?,?)", add
            )
        else:
            raise ValueError
        db.execute("UPDATE counter SET rev=rev+1")
        return db.execute("SELECT * FROM entries ORDER BY id DESC").fetchall()

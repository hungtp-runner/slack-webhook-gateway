import sqlite3
from contextlib import closing


class Full(Exception):
    pass


class Store:
    """Single-host SQLite spool. Keep all processes on a local persistent disk."""
    def __init__(self, path, capacity=1000):
        self.path = str(path)
        self.capacity = capacity
        with closing(self.connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, route TEXT NOT NULL, body BLOB NOT NULL,
                state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                due REAL NOT NULL, lease REAL NOT NULL DEFAULT 0,
                owner TEXT, result TEXT)""")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=0.5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        return db

    def enqueue(self, identity, route, body, now):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM jobs WHERE id=?", (identity,)).fetchone():
                return False
            # Bound all rows, including done/dead: do not silently erase dedup history.
            if db.execute("SELECT count(*) FROM jobs").fetchone()[0] >= self.capacity:
                raise Full()
            db.execute("INSERT INTO jobs(id,route,body,state,due) VALUES(?,?,?,'pending',?)",
                       (identity, route, body, now))
            return True

    def claim(self, now, owner):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT * FROM jobs WHERE
                (state='pending' AND due<=?) OR (state='sending' AND lease<=?)
                ORDER BY due,id LIMIT 1""", (now, now)).fetchone()
            if row is None:
                return None
            db.execute("UPDATE jobs SET state='sending',attempts=attempts+1,lease=?,owner=? WHERE id=?",
                       (now + 45, owner, row["id"]))
            return dict(db.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone())

    def finish(self, identity, owner, state, due, result):
        with closing(self.connect()) as db, db:
            db.execute("""UPDATE jobs SET state=?,due=?,result=?,owner=NULL,lease=0
                       WHERE id=? AND owner=? AND state='sending'""",
                       (state, due, result, identity, owner))

    def get(self, identity):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (identity,)).fetchone()
            return dict(row) if row else None

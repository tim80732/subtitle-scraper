"""A small database that several threads can use. Everything written inside together() is saved as one step or not at all."""
import contextlib
import json
import sqlite3
import threading


class Store:
    def __init__(self, path, schema):
        self.lock, self.depth = threading.RLock(), 0
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(schema + "CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY, value TEXT);")

    @contextlib.contextmanager
    def together(self):
        with self.lock:
            self.depth += 1
            try:
                yield
            except BaseException:
                self.depth -= 1
                if not self.depth:
                    self.db.rollback()
                raise
            self.depth -= 1
            if not self.depth:
                self.db.commit()

    def read(self, sql, *values):
        with self.lock:
            return self.db.execute(sql, values).fetchall()

    def one(self, sql, *values):
        """The first row, or None."""
        with self.lock:
            return self.db.execute(sql, values).fetchone()

    def write(self, sql, *values):
        with self.together():
            return self.db.execute(sql, values).lastrowid

    def setting(self, name, default=None):
        row = self.one("SELECT value FROM settings WHERE name = ?", name)
        return json.loads(row[0]) if row else default

    def set(self, name, value):
        if self.setting(name) != value:  # nothing is written to disk when nothing changed
            self.write("INSERT OR REPLACE INTO settings VALUES(?, ?)", name, json.dumps(value))
        return value

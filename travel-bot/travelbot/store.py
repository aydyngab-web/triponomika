"""SQLite. О пользователе хранится только номер чата, город вылета и его радары."""
import sqlite3
import threading
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, home TEXT, mode TEXT, campaign TEXT);
CREATE TABLE IF NOT EXISTS radars(id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, origin TEXT NOT NULL, dest TEXT NOT NULL,
  whn TEXT NOT NULL, round INTEGER NOT NULL, target INTEGER, last INTEGER, checked INTEGER NOT NULL DEFAULT 0,
  UNIQUE(uid, origin, dest, whn, round));
CREATE TABLE IF NOT EXISTS opens(uid INTEGER NOT NULL, campaign TEXT NOT NULL, PRIMARY KEY(uid, campaign));
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL, type TEXT NOT NULL,
  campaign TEXT NOT NULL, at INTEGER NOT NULL, order_ref TEXT, commission INTEGER);
CREATE TABLE IF NOT EXISTS orders(provider TEXT NOT NULL, order_id TEXT NOT NULL, ref TEXT NOT NULL, campaign TEXT NOT NULL,
  commission INTEGER NOT NULL, status TEXT NOT NULL, PRIMARY KEY(provider, order_id));
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


class Store:
    def __init__(self, path=":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.executescript("PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;" + SCHEMA)

    def q(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def run(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args).rowcount

    def user(self, uid):
        self.run("INSERT OR IGNORE INTO users(id) VALUES(?)", uid)
        return dict(self.q("SELECT * FROM users WHERE id=?", uid)[0])

    def set(self, uid, **values):
        assert set(values) <= {"home", "mode", "campaign"}
        self.user(uid)
        for k, v in values.items():
            self.run("UPDATE users SET %s=? WHERE id=?" % k, v, uid)

    def forget(self, uid):
        with self.lock:
            for table, col in (("users", "id"), ("radars", "uid"), ("opens", "uid")):
                self.run("DELETE FROM %s WHERE %s=?" % (table, col), uid)

    def meta(self, key, value=None):
        if value is not None:
            self.run("INSERT OR REPLACE INTO meta VALUES(?,?)", key, str(value))
        rows = self.q("SELECT v FROM meta WHERE k=?", key)
        return rows[0]["v"] if rows else None

    def add_event(self, type_, campaign, now, ref=None, commission=None):
        self.run("INSERT INTO events(event_id,type,campaign,at,order_ref,commission) VALUES(?,?,?,?,?,?)",
                 uuid.uuid4().hex, type_, campaign, int(now), ref, commission)

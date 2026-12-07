"""Per-user state for a standalone profile. Filesystem objects stay in providers."""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid


DEFAULTS = {
    "hidden": False, "extensions": True, "start": "/", "view": "auto",
    "icon_size": 48, "sort": "name", "theme": "system", "confirm_trash": True,
    "verify_copy": True, "sidebar": True, "width": 1100, "height": 700,
}
CHOICES = {
    "view": {"auto", "list", "gallery"}, "sort": {"name", "kind", "size", "modified"},
    "theme": {"system", "light", "dark", "contrast"},
}


class Profile:
    def __init__(self, root, state=None):
        base = Path(state or os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
        if state is None:
            base /= "unifa"
        identity = hashlib.sha256(os.fsencode(root.path) + str(root.identity).encode())
        self.path = base / identity.hexdigest()[:24]
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.mkdir(mode=0o700, exist_ok=True)
        info = self.path.lstat()
        if self.path.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("Небезопасный каталог профиля")
        self.db = self.path / "profile.sqlite3"
        self.fd = os.open(self.db, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
        try:
            with self.connect() as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version not in {0, 1}:
                    raise RuntimeError("Неподдерживаемая версия профиля")
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS objects(path TEXT PRIMARY KEY, object_id TEXT NOT NULL,
                        tags TEXT DEFAULT '[]', color TEXT DEFAULT '', favorite INTEGER DEFAULT 0);
                    CREATE TABLE IF NOT EXISTS recent(path TEXT PRIMARY KEY, object_id TEXT NOT NULL,
                        opened INTEGER NOT NULL);
                    CREATE TABLE IF NOT EXISTS bookmarks(name TEXT PRIMARY KEY, path TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, operation TEXT NOT NULL,
                        source TEXT, destination TEXT, state TEXT NOT NULL, detail TEXT DEFAULT '',
                        updated INTEGER NOT NULL);
                    CREATE TABLE IF NOT EXISTS job_plans(id TEXT PRIMARY KEY, plan TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS trash(id TEXT PRIMARY KEY, path TEXT NOT NULL,
                        object_id TEXT NOT NULL, created INTEGER NOT NULL, state TEXT NOT NULL);
                    PRAGMA user_version=1;
                """)
        finally:
            os.close(self.fd)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        try:
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def transaction_lock(self):
        lock = os.open(self.path / "jobs.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield
        finally:
            os.close(lock)

    def settings(self):
        with self.connect() as db:
            return DEFAULTS | {r["key"]: json.loads(r["value"])
                               for r in db.execute("SELECT key,value FROM settings")}

    def set_setting(self, key, value):
        if key not in DEFAULTS or type(value) is not type(DEFAULTS[key]):
            raise ValueError("Некорректная настройка")
        if key in CHOICES and value not in CHOICES[key]:
            raise ValueError("Недопустимое значение")
        bounds = {"icon_size": (32, 96), "width": (640, 4096), "height": (420, 2160)}
        if key in bounds and not bounds[key][0] <= value <= bounds[key][1]:
            raise ValueError("Значение вне допустимого диапазона")
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, json.dumps(value)))

    def new_job(self, operation, source, destination):
        job = uuid.uuid4().hex
        with self.connect() as db:
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?)",
                       (job, operation, source, destination, "queued", "", time.time_ns()))
        return job

    def job_state(self, job, state, detail=""):
        with self.connect() as db:
            db.execute("UPDATE jobs SET state=?, detail=?, updated=? WHERE id=?",
                       (state, detail, time.time_ns(), job))

    def jobs(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM jobs ORDER BY updated DESC LIMIT 100")]

    def rows(self, query, parameters=()):
        with self.connect() as db:
            return [dict(row) for row in db.execute(query, parameters)]

    def write(self, query, parameters):
        with self.connect() as db:
            db.execute(query, parameters)

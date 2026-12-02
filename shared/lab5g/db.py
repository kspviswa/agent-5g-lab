import sqlite3
from pathlib import Path
from threading import Lock


def data_dir() -> Path:
    import os

    path = Path(os.environ.get("LAB_DATA_DIR", "data"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def connect(filename: str) -> sqlite3.Connection:
    path = data_dir() / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    if filename == "settings.sqlite":
        path.touch(mode=0o600, exist_ok=True)
        path.chmod(0o600)
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


class LockedConnection:
    """Serialize writers inside one process. SQLite WAL covers other processes."""

    def __init__(self, filename: str) -> None:
        self.conn = connect(filename)
        self._lock = Lock()

    def execute(self, sql: str, params: tuple | list = ()) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.execute(sql, params)

    def executescript(self, sql: str) -> None:
        with self._lock:
            self.conn.executescript(sql)

    def close(self) -> None:
        with self._lock:
            self.conn.close()

"""Checkpointed per-row state in SQLite, so any stage can resume after an interruption."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path


class State:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = threading.Lock()
        self.db.execute("CREATE TABLE IF NOT EXISTS rows (row_id TEXT PRIMARY KEY, ord INTEGER, data TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
        self.db.commit()

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM rows").fetchone()[0]

    def put_many(self, rows: list[dict]) -> None:
        with self.lock:
            self.db.executemany(
                "INSERT INTO rows(row_id, ord, data) VALUES(?,?,?) "
                "ON CONFLICT(row_id) DO UPDATE SET data=excluded.data, ord=excluded.ord",
                [(r["row_id"], r["ord"], json.dumps(r, default=str)) for r in rows])
            self.db.commit()

    def all(self) -> list[dict]:
        return [json.loads(d) for (d,) in self.db.execute("SELECT data FROM rows ORDER BY ord")]

    def get(self, row_id: str) -> dict | None:
        r = self.db.execute("SELECT data FROM rows WHERE row_id=?", (row_id,)).fetchone()
        return json.loads(r[0]) if r else None

    def meta_get(self, k: str, default=None):
        r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else default

    def meta_set(self, k: str, v) -> None:
        with self.lock:
            self.db.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                            (k, json.dumps(v, default=str)))
            self.db.commit()

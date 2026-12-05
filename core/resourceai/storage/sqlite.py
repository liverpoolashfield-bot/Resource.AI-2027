"""SQLite implementation of the state port (stdlib only, single writer)."""
from __future__ import annotations

import json
import sqlite3
import threading


class SqliteState:
    def __init__(self, path: str) -> None:
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock, self._db:
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS proposals(
                    n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS ontology(
                    n INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT UNIQUE,
                    live INTEGER NOT NULL DEFAULT 0, body TEXT NOT NULL);
            """)

    def _run(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self._lock, self._db:
            return self._db.execute(sql, args).fetchall()

    def save_audit(self, seq: int, event: dict) -> None:
        self._run("INSERT INTO audit(seq, body) VALUES (?, ?)", (seq, json.dumps(event)))

    def load_audit(self) -> list[dict]:
        return [json.loads(r[0]) for r in self._run("SELECT body FROM audit ORDER BY seq")]

    def save_proposal(self, pid: str, proposal: dict) -> None:
        self._run("INSERT INTO proposals(id, body) VALUES (?, ?) "
                  "ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                  (pid, json.dumps(proposal)))

    def load_proposals(self) -> list[dict]:
        return [json.loads(r[0]) for r in self._run("SELECT body FROM proposals ORDER BY n")]

    def save_stewards(self, stewards: dict[str, list[str]]) -> None:
        self._run("INSERT INTO kv(key, body) VALUES ('stewards', ?) "
                  "ON CONFLICT(key) DO UPDATE SET body=excluded.body", (json.dumps(stewards),))

    def load_stewards(self) -> dict[str, list[str]]:
        rows = self._run("SELECT body FROM kv WHERE key='stewards'")
        return json.loads(rows[0][0]) if rows else {}

    def save_ontology(self, label: str, state: dict, live: bool = False) -> None:
        with self._lock, self._db:
            if live:
                self._db.execute("UPDATE ontology SET live=0")
            self._db.execute(
                "INSERT INTO ontology(label, live, body) VALUES (?, ?, ?) "
                "ON CONFLICT(label) DO UPDATE SET live=excluded.live, body=excluded.body",
                (label, int(live), json.dumps(state)))

    def load_ontology(self, label: str) -> dict | None:
        rows = self._run("SELECT body FROM ontology WHERE label=?", (label,))
        return json.loads(rows[0][0]) if rows else None

    def live_ontology(self) -> dict | None:
        rows = self._run("SELECT body FROM ontology WHERE live=1")
        return json.loads(rows[0][0]) if rows else None

    def ontology_labels(self) -> list[str]:
        return [r[0] for r in self._run("SELECT label FROM ontology ORDER BY n")]

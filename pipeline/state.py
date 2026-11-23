"""État local SQLite (`data/state.sqlite`) : cache HTTP et historique des écritures « AUTO si vide » ; historique des
offres, dédup, textes bruts et cache LLM viendront avec les phases 2 à 4."""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS http_cache (
    key          TEXT PRIMARY KEY,
    final_url    TEXT,
    status       INTEGER,
    content_type TEXT,
    body         TEXT,
    extra        TEXT,
    fetched_at   TEXT NOT NULL
);
-- ce que le pipeline a écrit lui-même dans une cellule « AUTO si vide » (pour distinguer une valeur périmée
-- du pipeline d'une correction de Yanis : seule la première peut être redécouverte, et seulement si le cabinet
-- a été renommé)
CREATE TABLE IF NOT EXISTS auto_writes (
    sheet      TEXT NOT NULL,
    cabinet    TEXT NOT NULL,
    header     TEXT NOT NULL,
    row        INTEGER NOT NULL,
    value      TEXT NOT NULL,
    written_at TEXT NOT NULL,
    PRIMARY KEY (sheet, cabinet, header)
);
-- offres suivies par `run` (cycle de vie SPEC §5 ; les lignes « Manuel » n'y figurent pas)
CREATE TABLE IF NOT EXISTS offers (
    id          TEXT PRIMARY KEY,
    source_key  TEXT NOT NULL,
    cabinet     TEXT,
    title       TEXT,
    lieu        TEXT,
    url         TEXT,
    other_urls  TEXT,
    last_values TEXT,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    missed      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS source_runs (
    source_key TEXT NOT NULL,
    run_at     TEXT NOT NULL,
    ok         INTEGER NOT NULL,
    n_offers   INTEGER NOT NULL,
    error      TEXT
);
"""


@dataclass
class CachedResponse:
    final_url: str
    status: int
    content_type: str
    body: str
    extra: dict[str, Any]
    fetched_at: datetime


class State:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.executescript(SCHEMA_SQL)
        self._pending: list[tuple[str, Any]] = []

    def cache_get(self, key: str, max_age: timedelta) -> CachedResponse | None:
        with self._lock:
            row = self._db.execute(
                "SELECT final_url, status, content_type, body, extra, fetched_at FROM http_cache WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        fetched_at = datetime.fromisoformat(row[5])
        if datetime.now() - fetched_at > max_age:
            return None
        return CachedResponse(row[0], row[1], row[2] or "", row[3] or "", json.loads(row[4] or "{}"), fetched_at)

    def cache_put(
        self, key: str, final_url: str, status: int, content_type: str, body: str, extra: dict[str, Any] | None = None
    ) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO http_cache VALUES (?, ?, ?, ?, ?, ?, ?)",
                (key, final_url, status, content_type, body, json.dumps(extra or {}), datetime.now().isoformat()),
            )
            self._db.commit()

    def record_auto_write(self, sheet: str, cabinet: str, header: str, row: int, value: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO auto_writes VALUES (?, ?, ?, ?, ?, ?)",
                (sheet, cabinet, header, row, value, datetime.now().isoformat()),
            )
            self._db.commit()

    def auto_writes_for(self, sheet: str, header: str) -> list[tuple[str, int, str]]:
        """[(cabinet au moment de l'écriture, ligne, valeur écrite)] pour une colonne."""
        with self._lock:
            return self._db.execute(
                "SELECT cabinet, row, value FROM auto_writes WHERE sheet = ? AND header = ?", (sheet, header)
            ).fetchall()

    # --- offres suivies (écritures différées : validées seulement après une sauvegarde réussie du tracker) ---
    def known_offers(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, source_key, cabinet, title, lieu, missed, last_values FROM offers").fetchall()
        return {r[0]: {"id": r[0], "source_key": r[1], "cabinet": r[2], "title": r[3], "lieu": r[4], "missed": r[5],
                       "values": json.loads(r[6] or "{}")} for r in rows}

    def pending_offer(self, oid: str, source_key: str, cabinet: str, title: str, lieu: str | None, url: str,
                      values: dict[str, Any], other_urls: list[str]) -> None:
        self._pending.append(("offer", (oid, source_key, cabinet, title, lieu, url, other_urls, values)))

    def pending_missed(self, oid: str, missed: int) -> None:
        self._pending.append(("missed", (oid, missed)))

    def commit_run(self, today: Any, sources: list[tuple[str, bool, int, str | None]]) -> None:
        now = datetime.now().isoformat()
        with self._lock:
            for kind, data in self._pending:
                if kind == "offer":
                    oid, source_key, cabinet, title, lieu, url, other_urls, values = data
                    self._db.execute(
                        """INSERT INTO offers (id, source_key, cabinet, title, lieu, url, other_urls, last_values,
                                               first_seen, last_seen, missed)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                           ON CONFLICT(id) DO UPDATE SET source_key=excluded.source_key, title=excluded.title,
                             lieu=excluded.lieu, url=excluded.url, other_urls=excluded.other_urls,
                             last_values=excluded.last_values, last_seen=excluded.last_seen, missed=0""",
                        (oid, source_key, cabinet, title, lieu, url, json.dumps(other_urls), json.dumps(values),
                         str(today), str(today)))
                else:
                    self._db.execute("UPDATE offers SET missed = ? WHERE id = ?", (data[1], data[0]))
            for key, ok, n, error in sources:
                self._db.execute("INSERT INTO source_runs VALUES (?, ?, ?, ?, ?)", (key, now, int(ok), n, error))
            self._db.commit()
            self._pending = []

    def last_source_runs(self) -> dict[str, tuple[str, bool, int, str | None]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT source_key, run_at, ok, n_offers, error FROM source_runs ORDER BY run_at").fetchall()
        return {r[0]: (r[1], bool(r[2]), r[3], r[4]) for r in rows}

    def close(self) -> None:
        with self._lock:
            self._db.close()

"""
Catálogo persistente en SQLite.

Clave primaria: "owner/repo" (full_name de GitHub). El valor es el registro
enriquecido: metadata cruda + salida del LLM + info de licencia + ruta a un
snippet opcional. first_seen/last_seen permiten reconstruir "de más
reciente a más antiguo" y detectar qué ya fue procesado (evita duplicar
llamadas al LLM en cada ciclo).
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS repos (
    full_name TEXT PRIMARY KEY,
    created_at TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    language TEXT,
    stars INTEGER DEFAULT 0,
    forks INTEGER DEFAULT 0,
    license_spdx TEXT,
    github_description TEXT,
    llm_summary TEXT,
    tags TEXT,              -- JSON list
    quality_score REAL,
    novelty_score REAL,
    risk_flags TEXT,        -- JSON list
    snippet_path TEXT,
    url TEXT
);
CREATE INDEX IF NOT EXISTS idx_repos_first_seen ON repos (first_seen);
"""


@dataclass
class RepoRecord:
    full_name: str
    created_at: Optional[str]
    language: Optional[str]
    stars: int
    forks: int
    license_spdx: Optional[str]
    github_description: Optional[str]
    llm_summary: str
    tags: list[str]
    quality_score: float
    novelty_score: float
    risk_flags: list[str]
    url: str
    snippet_path: Optional[str] = None


class CatalogStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path)
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def already_processed(self, full_name: str) -> bool:
        cur = self._conn.execute("SELECT 1 FROM repos WHERE full_name = ?", (full_name,))
        return cur.fetchone() is not None

    def upsert(self, record: RepoRecord) -> None:
        now = datetime.now(timezone.utc).isoformat()
        existing = self._conn.execute(
            "SELECT first_seen FROM repos WHERE full_name = ?", (record.full_name,)
        ).fetchone()
        first_seen = existing[0] if existing else now
        self._conn.execute(
            """
            INSERT INTO repos (full_name, created_at, first_seen, last_seen, language, stars, forks,
                                license_spdx, github_description, llm_summary, tags, quality_score,
                                novelty_score, risk_flags, snippet_path, url)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(full_name) DO UPDATE SET
                last_seen=excluded.last_seen, stars=excluded.stars, forks=excluded.forks,
                llm_summary=excluded.llm_summary, tags=excluded.tags,
                quality_score=excluded.quality_score, novelty_score=excluded.novelty_score,
                risk_flags=excluded.risk_flags, snippet_path=excluded.snippet_path
            """,
            (
                record.full_name, record.created_at, first_seen, now, record.language,
                record.stars, record.forks, record.license_spdx, record.github_description,
                record.llm_summary, json.dumps(record.tags, ensure_ascii=False), record.quality_score,
                record.novelty_score, json.dumps(record.risk_flags, ensure_ascii=False),
                record.snippet_path, record.url,
            ),
        )
        self._conn.commit()

    def get_recent(self, limit: int = 100) -> list[sqlite3.Row]:
        self._conn.row_factory = sqlite3.Row
        cur = self._conn.execute(
            "SELECT * FROM repos ORDER BY first_seen DESC LIMIT ?", (limit,)
        )
        return cur.fetchall()

    def get_seen_on_date(self, date_str: str) -> list[sqlite3.Row]:
        """date_str formato YYYY-MM-DD; filtra por first_seen ese día, más reciente primero."""
        self._conn.row_factory = sqlite3.Row
        cur = self._conn.execute(
            "SELECT * FROM repos WHERE substr(first_seen, 1, 10) = ? ORDER BY first_seen DESC",
            (date_str,),
        )
        return cur.fetchall()

    def iter_all(self) -> Iterator[sqlite3.Row]:
        self._conn.row_factory = sqlite3.Row
        cur = self._conn.execute("SELECT * FROM repos ORDER BY first_seen DESC")
        yield from cur

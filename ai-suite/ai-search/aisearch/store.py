"""SQLite store for files, chunks and their vectors (float16 blobs)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    mtime REAL NOT NULL,
    size INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    start INTEGER NOT NULL,
    text TEXT NOT NULL,
    vec BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_file ON chunks(file_id);
"""


@dataclass
class Hit:
    path: str
    score: float
    snippet: str
    start: int


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # meta -----------------------------------------------------------------
    def get_meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))

    @property
    def generation(self) -> int:
        """Bumped on every change, so a cached vector matrix knows it is stale."""
        return int(self.get_meta("generation") or 0)

    def _bump(self) -> None:
        self.set_meta("generation", str(self.generation + 1))

    def ensure_model(self, model: str) -> bool:
        """Record the model; if it changed, drop every vector. Returns True when cleared."""
        current = self.get_meta("model")
        if current == model:
            return False
        cleared = current is not None
        with self.db:
            if cleared:
                self.db.execute("DELETE FROM files")
            self.set_meta("model", model)
            self._bump()
        return cleared

    # files ----------------------------------------------------------------
    def file_states(self) -> dict[str, tuple[float, int]]:
        return {p: (m, s) for p, m, s in self.db.execute("SELECT path, mtime, size FROM files")}

    def replace_file(self, path: str, mtime: float, size: int,
                     chunks: list[tuple[int, str]], vectors: np.ndarray) -> None:
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors differ in length")
        blobs = vectors.astype(np.float16)
        with self.db:
            self.db.execute("DELETE FROM files WHERE path = ?", (path,))
            file_id = self.db.execute(
                "INSERT INTO files(path, mtime, size) VALUES (?, ?, ?)", (path, mtime, size)
            ).lastrowid
            self.db.executemany(
                "INSERT INTO chunks(file_id, start, text, vec) VALUES (?, ?, ?, ?)",
                [(file_id, start, text, blobs[i].tobytes()) for i, (start, text) in enumerate(chunks)],
            )
            self._bump()

    def remove_files(self, paths: list[str]) -> None:
        if not paths:
            return
        with self.db:
            self.db.executemany("DELETE FROM files WHERE path = ?", [(p,) for p in paths])
            self._bump()

    def counts(self) -> tuple[int, int]:
        files = self.db.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        chunks = self.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return files, chunks

    # vectors --------------------------------------------------------------
    def load_matrix(self) -> tuple[np.ndarray, np.ndarray]:
        """All chunk ids and their vectors as one float16 matrix."""
        rows = self.db.execute("SELECT id, vec FROM chunks ORDER BY id").fetchall()
        if not rows:
            return np.empty(0, dtype=np.int64), np.empty((0, 0), dtype=np.float16)
        ids = np.fromiter((r[0] for r in rows), dtype=np.int64, count=len(rows))
        matrix = np.stack([np.frombuffer(r[1], dtype=np.float16) for r in rows])
        return ids, matrix

    def chunk_details(self, chunk_ids: list[int]) -> dict[int, tuple[str, int, str]]:
        if not chunk_ids:
            return {}
        marks = ",".join("?" * len(chunk_ids))
        rows = self.db.execute(
            f"SELECT c.id, f.path, c.start, c.text FROM chunks c JOIN files f ON f.id = c.file_id "
            f"WHERE c.id IN ({marks})",
            chunk_ids,
        )
        return {cid: (path, start, text) for cid, path, start, text in rows}

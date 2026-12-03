"""Query the index. Vectors stay in memory only until the searcher is released."""

from __future__ import annotations

import threading
import time

import numpy as np
from ailang import Messages

from .embedder import Embedder
from .store import Hit, Store

_ = Messages("aisearch")


class Searcher:
    def __init__(self, store: Store, embedder: Embedder) -> None:
        self.store = store
        self.embedder = embedder
        self.lock = threading.RLock()
        self._ids: np.ndarray | None = None
        self._matrix: np.ndarray | None = None
        self._generation = -1
        self.last_used = 0.0

    @property
    def vectors_loaded(self) -> bool:
        return self._matrix is not None

    def _vectors(self) -> tuple[np.ndarray, np.ndarray]:
        generation = self.store.generation
        if self._matrix is None or generation != self._generation:
            self._ids, self._matrix = self.store.load_matrix()
            self._generation = generation
        return self._ids, self._matrix

    def _ranked(self, query: str, limit: int):
        """Chunk candidates for the query, best first: [(chunk id, score)] and their details."""
        with self.lock:
            self.last_used = time.monotonic()
            ids, matrix = self._vectors()
            if len(ids) == 0:
                return [], {}
            q = self.embedder.encode([query], kind="query")[0].astype(np.float32)
            if q.shape[0] != matrix.shape[1]:
                raise RuntimeError(_("The index was built with another model; run 'aisearch index'."))
            scores = _scores(matrix, q)
            # Enough candidates that `limit` distinct files survive grouping.
            take = min(len(scores), max(limit * 8, 64))
            top = np.argpartition(-scores, take - 1)[:take]
            top = top[np.argsort(-scores[top])]
            ranked = [(int(ids[i]), float(scores[i])) for i in top]
            return ranked, self.store.chunk_details([cid for cid, _score in ranked])

    def search(self, query: str, limit: int = 10) -> list[Hit]:
        """Best files for the query: each file scores by its best chunk."""
        query = query.strip()
        if not query:
            return []
        ranked, details = self._ranked(query, limit)
        best: dict[str, Hit] = {}
        for cid, score in ranked:
            if cid not in details:
                continue
            path, start, text = details[cid]
            if path not in best:
                best[path] = Hit(path=path, score=score, snippet=_snippet(text), start=start)
                if len(best) == limit:
                    break
        return list(best.values())

    def passages(self, query: str, limit: int = 6, per_file: int = 2) -> list[dict]:
        """Whole chunks for answering a question: the best ones, at most per_file from one file."""
        query = query.strip()
        if not query:
            return []
        ranked, details = self._ranked(query, limit)
        out: list[dict] = []
        counts: dict[str, int] = {}
        for cid, score in ranked:
            if cid not in details:
                continue
            path, start, text = details[cid]
            if counts.get(path, 0) >= per_file:
                continue
            counts[path] = counts.get(path, 0) + 1
            out.append({"path": path, "start": start, "text": text, "score": score})
            if len(out) == limit:
                break
        return out

    def release(self) -> None:
        with self.lock:
            self._ids = self._matrix = None
            self._generation = -1


def _scores(matrix: np.ndarray, q: np.ndarray, block: int = 16384) -> np.ndarray:
    """Cosine scores. The matrix stays float16 to halve its memory; each block is
    widened to float32 so the product uses BLAS instead of numpy's slow float16 path."""
    out = np.empty(len(matrix), dtype=np.float32)
    for start in range(0, len(matrix), block):
        out[start:start + block] = matrix[start:start + block].astype(np.float32) @ q
    return out


def _snippet(text: str, length: int = 160) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= length else flat[:length] + "…"

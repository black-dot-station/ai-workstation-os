"""Clipboard history, in place of Windows' own (the cbdhsvc service this build turns off).

Like Windows' history it lives in memory only and is gone after sign-out. Text
that password managers mark as private never gets in (see win.clipboard_is_private).
Search is by words; "Search with AI" ranks by meaning with the semantic-search model,
embedding only the entries that have no vector yet.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from ailang import Messages

_ = Messages("aitext")

MAX_ITEMS = 500
MAX_CHARS = 100_000


@dataclass
class Clip:
    text: str
    app: str = ""
    time: float = field(default_factory=time.time)
    vector: np.ndarray | None = None

    @property
    def preview(self) -> str:
        line = " ".join(self.text.split())
        return line[:120] + ("…" if len(line) > 120 else "")


class ClipHistory:
    def __init__(self, max_items: int = MAX_ITEMS) -> None:
        self.max_items = max_items
        self.items: list[Clip] = []          # newest first
        self.lock = threading.Lock()

    def add(self, text: str, app: str = "", when: float | None = None) -> bool:
        if not text or not text.strip() or len(text) > MAX_CHARS:
            return False
        with self.lock:
            # Copying the same text again moves it to the top instead of adding a copy.
            self.items = [c for c in self.items if c.text != text]
            self.items.insert(0, Clip(text, app, when or time.time()))
            del self.items[self.max_items:]
        return True

    def clear(self) -> None:
        with self.lock:
            self.items.clear()

    def search(self, query: str, limit: int = 50) -> list[Clip]:
        """Every word of the query must appear (case-insensitive), in the text or the app name."""
        words = query.lower().split()
        with self.lock:
            items = list(self.items)
        if not words:
            return items[:limit]
        return [c for c in items if all(w in (c.text + " " + c.app).lower() for w in words)][:limit]

    def semantic_search(self, query: str, embed: Callable[[list[str], str], np.ndarray],
                        limit: int = 20) -> list[Clip]:
        """embed(texts, kind) -> L2-normalised vectors; kind is 'query' or 'passage'."""
        with self.lock:
            items = list(self.items)
        missing = [c for c in items if c.vector is None]
        if missing:
            vectors = embed([c.text[:2000] for c in missing], "passage")
            for clip, vector in zip(missing, vectors):
                clip.vector = np.asarray(vector, dtype=np.float32)
        if not items or not query.strip():
            return items[:limit]
        q = np.asarray(embed([query], "query")[0], dtype=np.float32)
        scored = sorted(items, key=lambda c: float(c.vector @ q) if c.vector is not None else -1.0, reverse=True)
        return scored[:limit]


def ago(when: float, now: float | None = None) -> str:
    seconds = int((now or time.time()) - when)
    if seconds < 60:
        return _("now")
    if seconds < 3600:
        return _("{n} min ago", n=seconds // 60)
    if seconds < 86400:
        return _("{n} h ago", n=seconds // 3600)
    return _("{n} d ago", n=seconds // 86400)

"""Embedding models: Ollama in real use, a hashing stand-in for tests."""

from __future__ import annotations

import hashlib
import json
import threading
import time
import urllib.error
import urllib.request

import numpy as np
from ailang import Messages

from .config import Config

_ = Messages("aisearch")


class Embedder:
    """Base class: lazy load, explicit unload, normalized float32 output."""

    name = "base"

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.last_used = 0.0

    @property
    def loaded(self) -> bool:
        return False

    def encode(self, texts: list[str], kind: str) -> np.ndarray:
        raise NotImplementedError

    def unload(self) -> None:
        pass


class HashEmbedder(Embedder):
    """Character n-gram hashing. No download, no GPU; for tests and dry runs.

    It only matches shared characters, so it isn't semantic search.
    """

    name = "hash"

    def __init__(self, dim: int = 256) -> None:
        super().__init__()
        self.dim = dim

    def encode(self, texts: list[str], kind: str) -> np.ndarray:
        self.last_used = time.monotonic()
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            text = text.lower()
            for n in (2, 3):
                for i in range(len(text) - n + 1):
                    digest = hashlib.blake2b(text[i:i + n].encode(), digest_size=8).digest()
                    out[row, int.from_bytes(digest, "little") % self.dim] += 1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.maximum(norms, 1e-12)


class OllamaEmbedder(Embedder):
    """An embedding model served by Ollama (the same server as the suite's LLM).

    Ollama loads the model on the first request and frees it `keep_alive` after the
    last one, so this process never holds the model or a CUDA context itself."""

    def __init__(self, config: Config) -> None:
        super().__init__()
        self.name = config.model
        self.config = config
        self.url = config.ollama_url.rstrip("/")
        self._used = False

    @property
    def loaded(self) -> bool:
        """Whether Ollama is probably still holding the model for us."""
        return self._used and time.monotonic() - self.last_used < self.config.idle_unload_seconds

    def _post(self, path: str, body: dict, timeout: float) -> dict:
        request = urllib.request.Request(
            self.url + path, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:300]
            if error.code == 404:
                raise RuntimeError(_("Ollama has no model '{model}'. Run: ollama pull {model}",
                                     model=self.name)) from None
            raise RuntimeError(_("Ollama answered {code}: {detail}", code=error.code, detail=detail)) from None
        except urllib.error.URLError as error:
            raise RuntimeError(_("No Ollama at {url} ({reason}). Start Ollama.",
                                 url=self.url, reason=error.reason)) from None

    def encode(self, texts: list[str], kind: str) -> np.ndarray:
        prefix = self.config.query_prefix if kind == "query" else self.config.passage_prefix
        rows: list[list[float]] = []
        with self.lock:
            for start in range(0, len(texts), self.config.batch_size):
                batch = [prefix + t for t in texts[start:start + self.config.batch_size]]
                data = self._post("/api/embed", {
                    "model": self.name, "input": batch, "truncate": True,
                    "keep_alive": f"{int(self.config.idle_unload_seconds)}s",
                }, timeout=600)
                rows.extend(data["embeddings"])
            self._used = True
            self.last_used = time.monotonic()
        if not rows:
            return np.zeros((0, 0), dtype=np.float32)
        vectors = np.asarray(rows, dtype=np.float32)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.maximum(norms, 1e-12)

    def unload(self) -> None:
        """Ask Ollama to free the model now."""
        with self.lock:
            if not self._used:
                return
            self._used = False
            for path, body in (("/api/embed", {"model": self.name, "input": [], "keep_alive": 0}),
                               ("/api/generate", {"model": self.name, "keep_alive": 0})):
                try:
                    self._post(path, body, timeout=15)
                    return
                except RuntimeError:
                    continue  # Ollama gone, or this form not accepted: it still frees after keep_alive


def make_embedder(config: Config) -> Embedder:
    if config.model == "hash":
        return HashEmbedder()
    return OllamaEmbedder(config)

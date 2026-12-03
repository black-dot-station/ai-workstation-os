"""Notifications, their history file, and the local HTTP endpoint tools post to."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

LEVELS = ("info", "success", "warning", "error")
DEFAULT_PORT = 8766


def app_dir() -> Path:
    override = os.environ.get("AINOTIFY_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "ainotify"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ainotify"


@dataclass
class Notification:
    title: str
    body: str = ""
    level: str = "info"
    source: str = ""
    open: str | None = None        # file, folder or URL to open on click
    timeout: float = 8.0           # seconds on screen; 0 keeps it until clicked
    time: float = field(default_factory=time.time)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @classmethod
    def from_dict(cls, data: dict) -> "Notification":
        title = str(data.get("title") or "").strip()
        if not title:
            raise ValueError("title is required")
        level = data.get("level") or "info"
        if level not in LEVELS:
            raise ValueError(f"level must be one of {', '.join(LEVELS)}")
        return cls(
            title=title[:200],
            body=str(data.get("body") or "")[:2000],
            level=level,
            source=str(data.get("source") or "")[:50],
            open=data.get("open") or None,
            timeout=float(data.get("timeout", 8.0)),
        )


class History:
    """Append-only JSON lines file, trimmed to the newest `keep` entries."""

    def __init__(self, path: Path, keep: int = 500) -> None:
        self.path = path
        self.keep = keep
        self.lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def add(self, item: Notification) -> None:
        with self.lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(asdict(item), ensure_ascii=False) + "\n")
            lines = self.path.read_text(encoding="utf-8").splitlines()
            if len(lines) > self.keep * 2:
                self.path.write_text("\n".join(lines[-self.keep:]) + "\n", encoding="utf-8")

    def recent(self, limit: int = 50) -> list[dict]:
        with self.lock:
            if not self.path.exists():
                return []
            lines = self.path.read_text(encoding="utf-8").splitlines()
        items = []
        for line in reversed(lines):
            try:
                items.append(json.loads(line))
            except ValueError:
                continue
            if len(items) == limit:
                break
        return items


def make_server(port: int, history: History, show: Callable[[Notification], None]) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def _json(self, status: int, body) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            if self.path != "/notify":
                self._json(404, {"error": "not found"})
                return
            # A web page can't post here: browsers send an Origin header and a form content type.
            if self.headers.get("Origin") or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                self._json(403, {"error": "JSON from local programs only"})
                return
            try:
                length = min(int(self.headers.get("Content-Length") or 0), 65536)
                item = Notification.from_dict(json.loads(self.rfile.read(length) or b"{}"))
            except (ValueError, TypeError) as error:
                self._json(400, {"error": str(error)})
                return
            history.add(item)
            show(item)
            self._json(200, {"id": item.id})

        def do_GET(self) -> None:
            if self.path.startswith("/history"):
                self._json(200, history.recent())
            elif self.path == "/ping":
                self._json(200, {"ok": True})
            else:
                self._json(404, {"error": "not found"})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)

"""Post to ainotify when it's running; silently do nothing when it isn't."""

from __future__ import annotations

import json
import os
import urllib.request


def notify(title: str, body: str = "", level: str = "info", source: str = "", timeout: float = 8.0) -> bool:
    port = int(os.environ.get("AINOTIFY_PORT", "8766"))
    data = json.dumps({"title": title, "body": body, "level": level, "source": source,
                       "timeout": timeout}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(f"http://127.0.0.1:{port}/notify", data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=2):
            return True
    except OSError:
        return False

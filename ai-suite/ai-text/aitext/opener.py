"""Open the helper's windows from a desktop icon: 'aitext open chat|screen|clip'.

The running helper (aitext hotkeys) writes its pid and the id of its hotkey thread to
%LOCALAPPDATA%\\aisuite\\aitext.json. An icon posts that thread a WM_HOTKEY with one of the
OPEN ids below, so the window opens in the helper, exactly as with the keys, and works even
when another program has taken the key itself.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from ailang import Messages

_ = Messages("aitext")

# Not registered as keys: only icons send these.
OPEN_CHAT_ID, OPEN_SCREEN_ID, OPEN_CLIP_ID = 101, 102, 103
FEATURES = {"chat": OPEN_CHAT_ID, "screen": OPEN_SCREEN_ID, "clip": OPEN_CLIP_ID}
TASK = r"\aisuite\text"


def state_path() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "aisuite" / "aitext.json"


def write_state(thread_id: int) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pid": os.getpid(), "thread": thread_id}), encoding="utf-8")


def clear_state() -> None:
    """Remove the file if it is still this process's (a newer helper may have replaced it)."""
    path = state_path()
    try:
        if json.loads(path.read_text(encoding="utf-8")).get("pid") == os.getpid():
            path.unlink()
    except (OSError, ValueError, AttributeError):
        pass


def read_state() -> dict | None:
    try:
        state = json.loads(state_path().read_text(encoding="utf-8"))
        return state if isinstance(state, dict) and isinstance(state.get("thread"), int) else None
    except (OSError, ValueError):
        return None


def suite_root() -> Path:
    """C:\\aisuite: this Python is C:\\aisuite\\.venv\\Scripts\\python(w).exe."""
    return Path(sys.executable).resolve().parents[2]


def start_helper() -> None:
    """Start the helper through its scheduled task, else directly as the task would."""
    hidden = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run(["schtasks", "/run", "/tn", TASK], capture_output=True, creationflags=hidden,
                              timeout=30)
        if done.returncode == 0:
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    root = suite_root()
    pythonw = root / ".venv" / "Scripts" / "pythonw.exe"
    subprocess.Popen([str(pythonw), str(root / "windows" / "launch.pyw"), "text", "aitext.cli", "hotkeys"],
                     cwd=str(root), creationflags=hidden)


def open_feature(name: str, wait: float = 25.0) -> int:
    """Ask the running helper to open a window; start the helper first if it isn't running."""
    from . import win

    hotkey_id = FEATURES[name]
    state = read_state()
    if state and win.post_hotkey(state["thread"], state.get("pid", -1), hotkey_id):
        return 0
    start_helper()
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.5)
        fresh = read_state()
        if fresh and win.post_hotkey(fresh["thread"], fresh.get("pid", -1), hotkey_id):
            return 0
    win.message_box(_("The AI helper isn't running, so the window can't open. Restart the PC and try again. "
                      "If it still doesn't open, the log is in {path}.",
                      path=str(state_path().parent / "logs" / "text.log")),
                    _("AI Workstation"))
    return 1

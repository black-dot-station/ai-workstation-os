"""Toast windows in the bottom-right corner, drawn with Tk (no Windows notification service)."""

from __future__ import annotations

import os
import sys
import time
import webbrowser
from pathlib import Path

from ailang import candidates, system_language

from .core import Notification

COLORS = {"info": "#2563eb", "success": "#16a34a", "warning": "#d97706", "error": "#dc2626"}
WIDTH, GAP, MARGIN, TASKBAR = 360, 8, 12, 56
RUNNABLE = {".exe", ".bat", ".cmd", ".com", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".msi", ".lnk", ".scr", ".hta"}
MAX_ON_SCREEN = 5
# Windows UI fonts with the glyphs of the display language; Segoe UI for the rest.
FONTS = {"ja": "Yu Gothic UI", "ko": "Malgun Gothic", "zh-Hans": "Microsoft YaHei UI",
         "zh-Hant": "Microsoft JhengHei UI", "zh": "Microsoft YaHei UI"}


def ui_font(tag: str | None = None) -> str:
    for name in candidates(tag or system_language()):
        if name in FONTS:
            return FONTS[name]
    return "Segoe UI"


def safe_target(target: str | None) -> str | None:
    """What a click may open: http(s) URLs and existing files or folders. A program is
    never started; its folder opens instead."""
    if not target:
        return None
    if target.startswith(("http://", "https://")):
        return target
    path = Path(target)
    if not path.exists():
        return None
    if path.is_file() and path.suffix.lower() in RUNNABLE:
        return str(path.parent)
    return str(path)


def open_target(target: str | None) -> None:
    target = safe_target(target)
    if target is None:
        return
    if target.startswith(("http://", "https://")):
        webbrowser.open(target)
    elif sys.platform == "win32":
        os.startfile(target)  # noqa: S606 - checked by safe_target


def _no_activate(window) -> None:
    """Windows: show the toast without taking focus from what the user is typing in."""
    if sys.platform != "win32":
        return
    import ctypes
    GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST = -20, 0x08000000, 0x80, 0x8
    hwnd = int(window.wm_frame(), 16)
    user32 = ctypes.windll.user32
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST)


class Toasts:
    def __init__(self, root) -> None:
        import tkinter as tk
        self.tk = tk
        self.root = root
        self.open: list = []          # (window, expires_at or None)
        self.font = (ui_font(), 10) if sys.platform == "win32" else ("TkDefaultFont", 10)

    def show(self, note: Notification) -> None:
        tk = self.tk
        if len(self.open) >= MAX_ON_SCREEN:
            self._close(self.open[0][0])
        win = tk.Toplevel(self.root)
        win.title(note.title)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        frame = tk.Frame(win, background="#1f1f1f", highlightthickness=0)
        frame.pack(fill="both", expand=True)
        tk.Frame(frame, width=5, background=COLORS.get(note.level, COLORS["info"])).pack(side="left", fill="y")
        body = tk.Frame(frame, background="#1f1f1f")
        body.pack(side="left", fill="both", expand=True, padx=10, pady=8)
        head = f"{note.title}" + (f"  · {note.source}" if note.source else "")
        tk.Label(body, text=head, fg="#ffffff", bg="#1f1f1f", font=(self.font[0], 10, "bold"),
                 anchor="w", justify="left", wraplength=WIDTH - 40).pack(fill="x")
        if note.body:
            tk.Label(body, text=note.body, fg="#d4d4d4", bg="#1f1f1f", font=self.font,
                     anchor="w", justify="left", wraplength=WIDTH - 40).pack(fill="x", pady=(2, 0))

        def click(_event=None) -> None:
            open_target(note.open)
            self._close(win)

        for widget in (win, frame, body, *body.winfo_children()):
            widget.bind("<Button-1>", click)
            widget.bind("<Button-3>", lambda e: self._close(win))
        win.update_idletasks()
        _no_activate(win)
        expires = time.monotonic() + note.timeout if note.timeout > 0 else None
        self.open.append((win, expires))
        self._layout()
        if note.level == "error" and sys.platform == "win32":
            import winsound
            winsound.MessageBeep(winsound.MB_ICONHAND)

    def _close(self, win) -> None:
        self.open = [(w, e) for w, e in self.open if w is not win]
        win.destroy()
        self._layout()

    def _layout(self) -> None:
        """Stack toasts upwards from the bottom-right corner, newest at the bottom."""
        screen_w, screen_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        y = screen_h - TASKBAR - MARGIN
        for win, _ in reversed(self.open):
            height = win.winfo_reqheight()
            y -= height
            win.geometry(f"{WIDTH}x{height}+{screen_w - WIDTH - MARGIN}+{y}")
            y -= GAP

    def tick(self) -> None:
        now = time.monotonic()
        for win, expires in list(self.open):
            if expires is not None and now >= expires:
                self._close(win)

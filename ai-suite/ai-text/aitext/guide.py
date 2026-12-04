"""'What the AI can do': one window that shows each AI feature, how to start it, and lets you try it.

Opened from its desktop icon, and once at the first sign-in after setup, so the AI isn't a
mystery that gets removed for taking up space.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
from pathlib import Path
from tkinter import ttk

from ailang import Messages

from .llm import LlmConfig

_ = Messages("aitext")

FONT = ("Yu Gothic UI", 11)
BG, CARD, MUTED, ACCENT = "#f3f4f6", "#ffffff", "#667085", "#1849a9"


def scripts_dir() -> Path:
    """The venv's Scripts folder (aidiag.exe, aisetup.exe), next to this Python."""
    return Path(sys.executable).resolve().parent


def _new_console() -> int:
    return getattr(subprocess, "CREATE_NEW_CONSOLE", 0)


def open_feature(name: str) -> None:
    """Chat, screen text or clipboard history: in the running helper, like the icons."""
    from .opener import open_feature as send
    threading.Thread(target=send, args=(name,), daemon=True).start()


def open_explorer() -> None:
    subprocess.Popen([sys.executable, "-m", "aitext.cli", "explorer"])


def open_editor() -> None:
    subprocess.Popen([sys.executable, "-m", "aitext.cli", "editor"])


def open_terminal() -> None:
    """A PowerShell window that says how to use 'ai'. bin goes on its PATH here too, in case the
    PATH that setup changed hasn't reached this window's parent yet."""
    bin_dir = Path(sys.executable).resolve().parents[2] / "bin"
    hint = _("Type ai and what you want to do. For example:") + "\n  " + _("ai show the 5 biggest files in this folder")
    script = "Write-Host '" + hint.replace("'", "''") + "' -ForegroundColor Cyan"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    environment = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    subprocess.Popen(["powershell.exe", "-NoExit", "-EncodedCommand", encoded], cwd=str(Path.home()),
                     env=environment, creationflags=_new_console())


def open_check() -> None:
    exe = scripts_dir() / "aidiag.exe"
    subprocess.Popen(f'cmd.exe /c ""{exe}" check --hours 24 & pause"', creationflags=_new_console())


def open_setup() -> None:
    subprocess.Popen([str(scripts_dir() / "aisetup.exe"), "--pause"], creationflags=_new_console())


def ai_ready(config: LlmConfig) -> bool:
    """Whether the AI server answers (a model is then loaded on the first request)."""
    path = "/api/version" if config.api == "ollama" else "/v1/models"
    try:
        with urllib.request.urlopen(config.url.rstrip("/") + path, timeout=3) as response:
            json.loads(response.read().decode("utf-8"))
        return True
    except (OSError, ValueError):
        return False


class Guide:
    def __init__(self, config: LlmConfig) -> None:
        self.config = config
        self.calls: queue.Queue = queue.Queue()   # from worker threads, run on the Tk thread
        root = self.root = tk.Tk()
        root.title(_("What the AI can do"))
        root.configure(background=BG)
        root.bind("<Escape>", lambda e: root.destroy())
        self.wrap = int(420 * root.winfo_fpixels("1i") / 96)   # text width, in this display's pixels

        head = tk.Frame(root, background=BG)
        head.pack(fill="x", padx=20, pady=(16, 4))
        tk.Label(head, text=_("What the AI on this PC can do"), font=(FONT[0], 18, "bold"),
                 background=BG, anchor="w").pack(fill="x")
        tk.Label(head, text=_("The AI runs on this PC's graphics card (GPU). What you write and your files "
                              "are not sent anywhere, and it works without the internet."),
                 font=FONT, background=BG, foreground=MUTED, anchor="w", justify="left",
                 wraplength=self.wrap * 2).pack(fill="x", pady=(2, 0))
        self.status = tk.Label(head, text=_("Checking the AI…"), font=FONT, background=BG, anchor="w")
        self.status.pack(fill="x", pady=(4, 0))

        # The cards scroll, so the window fits on smaller screens.
        body = tk.Frame(root, background=BG)
        body.pack(fill="both", expand=True, padx=14, pady=4)
        canvas = tk.Canvas(body, background=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        grid = tk.Frame(canvas, background=BG)
        inner = canvas.create_window(0, 0, window=grid, anchor="nw")
        grid.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(inner, width=e.width))
        root.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))
        grid.columnconfigure((0, 1), weight=1, uniform="card")
        cards = [
            (_("AI chat"), _("Ask anything. It can also look at the screen, or answer from your own files."),
             _("Ctrl+Alt+C, or the AI chat icon"), _("Open"), lambda c: open_feature("chat")),
            (_("Proofread"), _("Fixes mistakes in the text you selected, in any app."),
             _("Select text, then Ctrl+Alt+P"), _("Try it"), lambda c: self.demo(c, "proof")),
            (_("Translate"), _("Translates the text you selected, in any app."),
             _("Select text, then Ctrl+Alt+T"), _("Try it"), lambda c: self.demo(c, "translate")),
            (_("Screen text"), _("Reads the text in a part of the screen, even in pictures, and translates "
                                 "or explains it."),
             _("Ctrl+Alt+S, then drag around it"), _("Open"), lambda c: open_feature("screen")),
            (_("Clipboard history"), _("Brings back what you copied earlier. The AI finds it by meaning."),
             _("Ctrl+Alt+V, or the Clipboard history icon"), _("Open"), lambda c: open_feature("clip")),
            (_("AI Explorer"), _("Finds files by what they are about, and summarises them or answers "
                                 "questions about them."),
             _("The AI Explorer icon, or right-click a file: Summarise or ask with AI"), _("Open"),
             lambda c: open_explorer()),
            (_("AI Editor"), _("Say what you want done and the AI writes the PowerShell, batch or Python "
                               "code. It explains code, fixes it, runs it, and fixes it again from the error."),
             _("The AI Editor icon, or right-click a script: Open in AI Editor"), _("Open"),
             lambda c: open_editor()),
            (_("ai in the command line"), _("In Command Prompt or PowerShell, type ai and what you want to do: "
                                            "the AI writes the command and runs it if you say y."),
             _("e.g. ai show the 5 biggest files in this folder"), _("Try it"), lambda c: open_terminal()),
            (_("PC check"), _("Reads Windows' records and explains problems in plain words. It also tells "
                              "you by itself when something goes wrong."),
             _("The PC check icon (it also checks every hour)"), _("Check now"), lambda c: open_check()),
            (_("AI setup"), _("Turned off a Windows feature you need? Tell the AI and it turns it back on."),
             _("The AI setup icon"), _("Open"), lambda c: open_setup()),
        ]
        for n, (title, what, how, button, action) in enumerate(cards):
            self.card(grid, n // 2, n % 2, title, what, how, button, action)

        foot = tk.Frame(root, background=BG)
        foot.pack(fill="x", padx=20, pady=(4, 16))
        tk.Label(foot, text=_("You can open this window again from the \"What the AI can do\" icon on the desktop."),
                 font=FONT, background=BG, foreground=MUTED, anchor="w").pack(side="left")
        tk.Button(foot, text=_("Close (Esc)"), command=root.destroy, font=FONT).pack(side="right")

        threading.Thread(target=self._check, daemon=True).start()
        root.after(50, self._pump)
        root.update_idletasks()   # as big as the cards, but no taller than the screen; in the middle
        spare = root.winfo_reqheight() - canvas.winfo_reqheight()
        canvas.configure(width=grid.winfo_reqwidth(),
                         height=min(grid.winfo_reqheight(), root.winfo_screenheight() - spare - 100))
        root.update_idletasks()
        x = (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2
        y = (root.winfo_screenheight() - root.winfo_reqheight()) // 3
        root.geometry(f"+{max(0, x)}+{max(0, y)}")

    def card(self, parent, row, column, title, what, how, button, action) -> None:
        frame = tk.Frame(parent, background=CARD, highlightbackground="#d0d5dd", highlightthickness=1)
        frame.grid(row=row, column=column, sticky="nsew", padx=6, pady=6)
        frame.columnconfigure(0, weight=1)
        tk.Label(frame, text=title, font=(FONT[0], 13, "bold"), background=CARD, foreground=ACCENT,
                 anchor="w").grid(row=0, column=0, sticky="w", padx=12, pady=(10, 0))
        tk.Label(frame, text=what, font=FONT, background=CARD, anchor="w", justify="left",
                 wraplength=self.wrap).grid(row=1, column=0, sticky="w", padx=12)
        tk.Label(frame, text=how, font=(FONT[0], 10), background=CARD, foreground=MUTED, anchor="w",
                 justify="left", wraplength=self.wrap).grid(row=2, column=0, sticky="w", padx=12, pady=(4, 10))
        result = tk.Label(frame, text="", font=(FONT[0], 10), background=CARD, anchor="w", justify="left",
                          wraplength=self.wrap)
        result.grid(row=3, column=0, columnspan=2, sticky="w", padx=12)
        tk.Button(frame, text=button, font=FONT, command=lambda: action(result)).grid(
            row=0, column=1, rowspan=3, sticky="e", padx=12)

    def demo(self, label: tk.Label, mode: str) -> None:
        """Proofread or translate an example sentence right here."""
        from .tasks import run
        sample = (_("I has wrote this sentense quick, so it have some mistake.") if mode == "proof"
                  else _("The meeting starts at ten tomorrow. Please bring the slides."))
        label.config(text=_("Example: {text}", text=sample) + "\n" + _("Working… ({model})", model=self.config.model),
                     foreground="#101828")

        def work() -> None:
            try:
                text = _("Example: {text}", text=sample) + "\n→ " + run(mode, sample, self.config)
                color = "#067647"
            except Exception as error:   # shown in the card
                text, color = _("Error: {error}", error=error), "#b42318"
            self.calls.put(lambda: label.winfo_exists() and label.config(text=text, foreground=color))
        threading.Thread(target=work, daemon=True).start()

    def _check(self, tries: int = 18, interval: float = 10.0) -> None:
        """At sign-in the AI may still be starting: look again every 10 s for 3 minutes."""
        for attempt in range(tries):
            if ai_ready(self.config):
                text = _("The AI is ready ({model}).", model=self.config.model)
                self.calls.put(lambda: self.status.config(text=text, foreground="#067647"))
                return
            if attempt == 0:
                text = _("The AI isn't answering yet. Wait a minute after signing in, or restart the PC.")
                self.calls.put(lambda: self.status.config(text=text, foreground="#b42318"))
            time.sleep(interval)

    def _pump(self) -> None:
        while not self.calls.empty():
            self.calls.get()()
        self.root.after(50, self._pump)

    def run(self) -> int:
        self.root.mainloop()
        return 0


def run_guide(config: LlmConfig) -> int:
    if sys.platform == "win32":
        from . import win
        win.dpi_aware()
    return Guide(config).run()

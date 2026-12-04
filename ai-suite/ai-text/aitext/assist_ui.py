"""Tk windows for the chat (in place of Copilot), reading the screen, and clipboard history.

Every window runs on the Tk thread. Slow work goes through background(fn, done):
fn runs on a worker thread and done(result, error) runs back on the Tk thread.
"""

from __future__ import annotations

import os
import tkinter as tk
from typing import Callable

from ailang import Messages

from . import assist
from .cliphistory import ClipHistory, ago
from .llm import LlmConfig

_ = Messages("aitext")

FONT = ("Yu Gothic UI", 11)
Background = Callable[[Callable[[], object], Callable[[object, str | None], None]], None]


def place_box(pointer: tuple[int, int], size: tuple[int, int],
              area: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """(width, height, x, y) near the pointer, shrunk and moved to fit inside the work area.

    Leaves room for the title bar and border, which the geometry doesn't include."""
    (px, py), (width, height), (left, top, right, bottom) = pointer, size, area
    width = max(200, min(width, right - left - 16))
    height = max(150, min(height, bottom - top - 48))
    x = min(max(left, px - width // 2), right - width - 16)
    y = min(max(top, py - 80), bottom - height - 48)
    return width, height, max(left, x), max(top, y)


def _place(win, width: int, height: int) -> None:
    pointer = win.winfo_pointerx(), win.winfo_pointery()
    area = None
    try:
        from .win import work_area
        area = work_area(*pointer)
    except (ImportError, OSError, AttributeError):   # not Windows
        pass
    area = area or (0, 0, win.winfo_screenwidth(), win.winfo_screenheight())
    w, h, x, y = place_box(pointer, (width, height), area)
    win.geometry(f"{w}x{h}+{x}+{y}")


class ChatWindow:
    """Ask anything; optionally about the selected text, the screen, or your own files."""

    def __init__(self, root, config: LlmConfig, background: Background, on_close) -> None:
        self.config, self.background, self.on_close = config, background, on_close
        self.conversation = assist.Conversation(config)
        self.selection: str | None = None
        self.screen_b64: str | None = None
        self.busy = False
        win = self.win = tk.Toplevel(root)
        win.title(_("AI chat"))
        win.attributes("-topmost", True)
        _place(win, 720, 560)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())

        # Growing boxes get a small base height (here and below): they fill the space left over
        # instead of pushing the input and buttons off the bottom of a small window.
        self.log = tk.Text(win, height=6, wrap="char", font=FONT, state="disabled", relief="flat", background="#f6f6f6")
        self.log.tag_configure("you", foreground="#1849a9", font=(FONT[0], FONT[1], "bold"))
        self.log.tag_configure("ai", foreground="#101828")
        self.log.tag_configure("note", foreground="#667085")
        self.log.tag_configure("link", foreground="#1570ef", underline=True)
        self.log.tag_bind("link", "<Button-1>", self._open_link)
        self.log.tag_bind("link", "<Enter>", lambda e: self.log.config(cursor="hand2"))
        self.log.tag_bind("link", "<Leave>", lambda e: self.log.config(cursor=""))
        self.log.pack(fill="both", expand=True, padx=10, pady=(10, 4))

        options = tk.Frame(win)
        options.pack(fill="x", padx=10)
        self.use_selection = tk.BooleanVar(value=False)
        self.use_screen = tk.BooleanVar(value=False)
        self.use_files = tk.BooleanVar(value=False)
        self.selection_box = tk.Checkbutton(options, text=_("Selected text"), variable=self.use_selection,
                                            font=FONT)
        self.selection_box.pack(side="left")
        tk.Checkbutton(options, text=_("Show the screen"), variable=self.use_screen, font=FONT).pack(side="left", padx=8)
        tk.Checkbutton(options, text=_("Answer from my files"), variable=self.use_files, font=FONT).pack(side="left")

        self.entry = tk.Text(win, height=3, wrap="char", font=FONT, undo=True)
        self.entry.pack(fill="x", padx=10, pady=4)
        self.entry.bind("<Control-Return>", lambda e: (self.send(), "break")[1])
        bar = tk.Frame(win)
        bar.pack(fill="x", padx=10, pady=(0, 10))
        self.send_button = tk.Button(bar, text=_("Send (Ctrl+Enter)"), command=self.send)
        self.send_button.pack(side="left")
        tk.Button(bar, text=_("New conversation"), command=self.reset).pack(side="left", padx=6)
        self.status = tk.Label(bar, text=f"{config.model}", anchor="e", font=FONT, foreground="#667085")
        self.status.pack(side="right")
        self._note(_("Type a question and press Ctrl+Enter. You can also ask about the screen or your files."))

    def refresh(self, selection: str | None, screen_b64: str | None) -> None:
        """Called on each hotkey press: what was selected and on screen just then."""
        self.selection, self.screen_b64 = selection, screen_b64
        self.use_selection.set(bool(selection))
        state = "normal" if selection else "disabled"
        label = _("Selected text ({n} characters)", n=len(selection)) if selection else _("Selected text (none)")
        self.selection_box.config(state=state, text=label)
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
        self.entry.focus_set()

    def _write(self, text: str, tag: str) -> None:
        self.log.config(state="normal")
        self.log.insert("end", text, tag)
        self.log.config(state="disabled")
        self.log.see("end")

    def _note(self, text: str) -> None:
        self._write(text + "\n\n", "note")

    def _open_link(self, event) -> None:
        index = self.log.index(f"@{event.x},{event.y}")
        for start, end in zip(*[iter(self.log.tag_ranges("link"))] * 2):
            if self.log.compare(start, "<=", index) and self.log.compare(index, "<", end):
                path = self.log.get(start, end)
                if os.path.exists(path):
                    os.startfile(path)   # noqa: S606  the user clicked a file the answer cites
                return

    def send(self) -> None:
        question = self.entry.get("1.0", "end-1c").strip()
        if not question or self.busy:
            return
        self.entry.delete("1.0", "end")
        self._write(_("You:") + " ", "you")
        extras = [name for flag, name in ((self.use_selection.get() and self.selection, _("selected text")),
                                          (self.use_screen.get() and self.screen_b64, _("screen")),
                                          (self.use_files.get(), _("files"))) if flag]
        line = _("{question} ({items})", question=question, items=_(", ").join(extras)) if extras else question
        self._write(line + "\n", "you")
        self.busy = True
        self.send_button.config(state="disabled")
        self.status.config(text=_("Thinking…"))

        if self.use_files.get():
            work = lambda: self.conversation.ask_files(question)   # noqa: E731
        else:
            selection = self.selection if self.use_selection.get() else None
            image = self.screen_b64 if self.use_screen.get() else None
            work = lambda: (self.conversation.ask(question, image, selection), [])   # noqa: E731
        self.background(work, self._answered)

    def _answered(self, result, error: str | None) -> None:
        if not self.win.winfo_exists():
            return
        self.busy = False
        self.send_button.config(state="normal")
        self.status.config(text=self.config.model)
        if error:
            self._write(_("Error: {error}", error=error) + "\n\n", "note")
            return
        answer, sources = result
        self._write(answer + "\n", "ai")
        for n, path in sources:
            self._write(f"  [{n}] ", "note")
            self._write(path, "link")
            self._write("\n", "note")
        self._write("\n", "ai")

    def reset(self) -> None:
        self.conversation = assist.Conversation(self.config)
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")
        self._note(_("This is a new conversation."))

    def close(self) -> None:
        # Hidden, not destroyed: the next hotkey brings the same conversation back.
        self.win.withdraw()
        self.on_close(self)


class ImageReader:
    """The part of the screen the user picked: read its text, translate it, or explain it."""

    def __init__(self, root, image, config: LlmConfig, background: Background, on_close) -> None:
        from PIL import ImageTk

        self.config, self.background, self.on_close = config, background, on_close
        self.image_b64 = assist.png_base64(image)
        win = self.win = tk.Toplevel(root)
        win.title(_("Screen text"))
        win.attributes("-topmost", True)
        _place(win, 640, 480)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        thumb = image.copy()
        thumb.thumbnail((600, 120))
        self.photo = ImageTk.PhotoImage(thumb)
        tk.Label(win, image=self.photo).pack(padx=10, pady=(10, 4))
        self.status = tk.Label(win, text="", anchor="w", font=FONT)
        self.status.pack(fill="x", padx=10)
        self.text = tk.Text(win, height=6, wrap="char", font=FONT, undo=True)
        self.text.pack(fill="both", expand=True, padx=10, pady=4)
        bar = tk.Frame(win)
        bar.pack(fill="x", padx=10, pady=(0, 10))
        self.buttons = [tk.Button(bar, text=label, command=lambda m=mode: self.run(m))
                        for mode, label in (("ocr", _("Read the text")), ("translate", _("Translate")),
                                            ("explain", _("Explain")))]
        for button in self.buttons:
            button.pack(side="left", padx=(0, 6))
        tk.Button(bar, text=_("Copy"), command=self.copy).pack(side="left", padx=6)
        tk.Button(bar, text=_("Close (Esc)"), command=self.close).pack(side="right")
        win.focus_force()
        self.run("ocr")

    def run(self, mode: str) -> None:
        model = self.config.model
        working = {"ocr": _("Reading the text… ({model})", model=model),
                   "translate": _("Translating… ({model})", model=model),
                   "explain": _("Writing an explanation… ({model})", model=model)}
        self.status.config(text=working[mode])
        for button in self.buttons:
            button.config(state="disabled")
        self.background(lambda: assist.read_image(self.config, self.image_b64, mode), self._done)

    def _done(self, result, error: str | None) -> None:
        if not self.win.winfo_exists():
            return
        for button in self.buttons:
            button.config(state="normal")
        if error:
            self.status.config(text=_("Error: {error}", error=error))
            return
        self.status.config(text=_("Done. You can edit the text before you copy it."))
        self.text.delete("1.0", "end")
        self.text.insert("1.0", result)

    def copy(self) -> None:
        from . import win
        win.set_clipboard_text(self.text.get("1.0", "end-1c"))
        self.status.config(text=_("Copied"))

    def close(self) -> None:
        self.win.destroy()
        self.on_close(self)


class Countdown:
    """A few seconds to bring a window to the front before the screen is captured (desktop icon)."""

    def __init__(self, root, seconds: int, on_done) -> None:
        self.root, self.left, self.on_done = root, seconds, on_done
        win = self.win = tk.Toplevel(root)
        win.title(_("Screen text"))
        win.attributes("-topmost", True)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        self.label = tk.Label(win, font=(FONT[0], 13), justify="left", padx=16, pady=12)
        self.label.pack()
        tk.Button(win, text=_("Cancel"), command=self.cancel).pack(pady=(0, 12))
        self.tick()
        win.update_idletasks()   # top centre, sized to the text
        x = (win.winfo_screenwidth() - win.winfo_reqwidth()) // 2
        win.geometry(f"+{max(0, x)}+40")

    def tick(self) -> None:
        if not self.win.winfo_exists():
            return
        if self.left <= 0:
            self.win.destroy()
            self.root.after(250, self.on_done)   # once this window is off the screen
            return
        self.label.config(text=_("Bring the window you want to read to the front.\n"
                                 "The screen is captured in {n} s, then drag around the text.", n=self.left))
        self.left -= 1
        self.win.after(1000, self.tick)

    def cancel(self) -> None:
        self.left = -1
        self.win.destroy()


class ClipWindow:
    """Pick from the clipboard history, like Win+V; Enter pastes into the window you came from.

    Opened from the desktop icon there is no such window (hwnd None): Enter copies instead."""

    def __init__(self, root, history: ClipHistory, hwnd, embed, background: Background, on_close) -> None:
        self.history, self.hwnd, self.embed = history, hwnd, embed
        self.background, self.on_close = background, on_close
        self.shown = []
        win = self.win = tk.Toplevel(root)
        win.title(_("Clipboard history"))
        win.attributes("-topmost", True)
        _place(win, 620, 460)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        self.query = tk.StringVar()
        entry = tk.Entry(win, textvariable=self.query, font=FONT)
        entry.pack(fill="x", padx=10, pady=(10, 4))
        entry.bind("<Return>", lambda e: self.paste())
        entry.bind("<Control-Return>", lambda e: self.ai_search())
        entry.bind("<Down>", lambda e: self._move(1))
        entry.bind("<Up>", lambda e: self._move(-1))
        self.query.trace_add("write", lambda *args: self.filter())
        self.list = tk.Listbox(win, height=6, font=FONT, activestyle="dotbox")
        self.list.pack(fill="both", expand=True, padx=10)
        self.list.bind("<Double-Button-1>", lambda e: self.paste())
        bar = tk.Frame(win)
        bar.pack(fill="x", padx=10, pady=8)
        tk.Button(bar, text=_("Paste (Enter)") if hwnd else _("Copy (Enter)"), command=self.paste).pack(side="left")
        self.ai_button = tk.Button(bar, text=_("Search with AI (Ctrl+Enter)"), command=self.ai_search)
        self.ai_button.pack(side="left", padx=6)
        tk.Button(bar, text=_("Clear history"), command=self.clear).pack(side="left")
        self.status = tk.Label(bar, text="", font=FONT, foreground="#667085")
        self.status.pack(side="right")
        self.filter()
        # Take the keyboard once the window is on screen, then hand it to the filter box
        # (forcing focus on the window after the box would leave the box without it).
        win.after(50, lambda: (win.focus_force(), entry.focus_set()))

    def _show(self, clips) -> None:
        self.shown = list(clips)
        self.list.delete(0, "end")
        for clip in self.shown:
            app = f" [{clip.app}]" if clip.app else ""
            self.list.insert("end", f"{ago(clip.time)}{app}  {clip.preview}")
        if self.shown:
            self.list.selection_set(0)
        self.status.config(text=_("{shown} of {total}", shown=len(self.shown), total=len(self.history.items)))

    def filter(self) -> None:
        self._show(self.history.search(self.query.get()))

    def ai_search(self) -> None:
        query = self.query.get().strip()
        if not query:
            return
        self.ai_button.config(state="disabled")
        self.status.config(text=_("Searching by meaning…"))
        self.background(lambda: self.history.semantic_search(query, self.embed), self._ai_done)

    def _ai_done(self, result, error: str | None) -> None:
        if not self.win.winfo_exists():
            return
        self.ai_button.config(state="normal")
        if error:
            self.status.config(text=_("Error: {error}", error=error))
            return
        self._show(result)

    def _move(self, step: int) -> None:
        if not self.shown:
            return
        current = (self.list.curselection() or (0,))[0]
        new = max(0, min(len(self.shown) - 1, current + step))
        self.list.selection_clear(0, "end")
        self.list.selection_set(new)
        self.list.see(new)

    def paste(self) -> None:
        selected = self.list.curselection()
        if not selected:
            return
        text = self.shown[selected[0]].text
        self.close()
        import threading
        from . import win
        if not self.hwnd:
            win.set_clipboard_text(text)
            return
        threading.Thread(target=win.paste_into, args=(self.hwnd, text, None), daemon=True).start()

    def clear(self) -> None:
        self.history.clear()
        self.filter()

    def close(self) -> None:
        self.win.destroy()
        self.on_close(self)

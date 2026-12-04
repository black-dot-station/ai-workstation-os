"""Windows resident helper: select text anywhere, press a hotkey, review, replace.

Threads: Tk runs on the main thread; the hotkey message loop has its own thread;
each LLM request runs on a worker thread and hands its result to Tk through a queue.
"""

from __future__ import annotations

import queue
import sys
import threading
import time
from dataclasses import dataclass

from ailang import Messages

from .llm import LlmConfig
from .opener import OPEN_CHAT_ID, OPEN_CLIP_ID, OPEN_SCREEN_ID, clear_state, write_state
from .tasks import LANGUAGES, detect_target, diff_segments, run

_ = Messages("aitext")

PROOF_ID, TRANSLATE_ID = 1, 2
FONT = ("Yu Gothic UI", 11)


@dataclass
class Job:
    mode: str
    text: str | None          # None: nothing was selected
    hwnd: object
    saved_clipboard: str | None


class Popup:
    def __init__(self, tk, root, job: Job, config: LlmConfig, target: str | None, on_close) -> None:
        import tkinter as tkmod
        self.tk = tkmod
        self.job, self.on_close = job, on_close
        self.done = False
        win = self.win = tkmod.Toplevel(root)
        win.title(_("aitext proofreading") if job.mode == "proof" else _("aitext translation"))
        win.attributes("-topmost", True)
        from .assist_ui import _place
        _place(win, 640, 420)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        win.bind("<Control-Return>", lambda e: self.replace())

        self.status = tkmod.Label(win, text=_("Working…"), anchor="w", font=FONT)
        self.status.pack(fill="x", padx=10, pady=(8, 4))
        self.view = tkmod.Text(win, height=7, wrap="char", font=FONT, relief="flat", background="#f4f4f4")
        self.view.tag_configure("del", foreground="#b42318", overstrike=True)
        self.view.tag_configure("add", foreground="#067647", underline=True)
        self.view.pack(fill="both", expand=True, padx=10)
        tkmod.Label(win, text=_("Result (you can edit it)"), anchor="w", font=FONT).pack(fill="x", padx=10, pady=(6, 0))
        self.result = tkmod.Text(win, height=7, wrap="char", font=FONT, undo=True)
        self.result.pack(fill="both", expand=True, padx=10)
        bar = tkmod.Frame(win)
        bar.pack(fill="x", padx=10, pady=8)
        self.replace_button = tkmod.Button(bar, text=_("Replace (Ctrl+Enter)"), command=self.replace, state="disabled")
        self.replace_button.pack(side="left")
        tkmod.Button(bar, text=_("Copy"), command=self.copy).pack(side="left", padx=6)
        tkmod.Button(bar, text=_("Close (Esc)"), command=self.close).pack(side="right")
        win.focus_force()

        if job.text is None:
            self.status.config(text=_("No text is selected. Select some text, then press the hotkey."))
            return
        self.view.insert("1.0", job.text)
        self.view.config(state="disabled")
        if job.mode == "translate":
            code = target or detect_target(job.text)
            if code:
                self.status.config(text=_("Translating into {language}… ({model})",
                                          language=_(LANGUAGES.get(code, code)), model=config.model))
            else:   # the model tells the display language from English itself
                self.status.config(text=_("Translating… ({model})", model=config.model))
        else:
            self.status.config(text=_("Proofreading… ({model})", model=config.model))

    def show_result(self, result: str | None, error: str | None) -> None:
        if self.done:
            return
        if error:
            self.status.config(text=_("Error: {error}", error=error))
            return
        self.result.insert("1.0", result)
        self.replace_button.config(state="normal")
        if self.job.mode == "proof":
            segments = diff_segments(self.job.text, result)
            changes = sum(1 for op, _text in segments if op != "=")
            self.view.config(state="normal")
            self.view.delete("1.0", "end")
            for op, text in segments:
                self.view.insert("end", text, {"-": "del", "+": "add", "=": ()}[op])
            self.view.config(state="disabled")
            self.status.config(text=_("Changes: {n}", n=changes) if changes else _("Nothing to correct"))
        else:
            self.status.config(text=_("Translated"))
        self.result.focus_set()

    def _text(self) -> str:
        return self.result.get("1.0", "end-1c")

    def replace(self) -> None:
        if self.replace_button["state"] == "disabled":
            return
        text = self._text()
        self._finish()
        from . import win
        threading.Thread(target=win.paste_into, args=(self.job.hwnd, text, self.job.saved_clipboard),
                         daemon=True).start()

    def copy(self) -> None:
        from . import win
        text = self._text() or (self.job.text or "")
        self._finish()
        win.set_clipboard_text(text)

    def close(self) -> None:
        from . import win
        self._finish()
        if self.job.saved_clipboard is not None:
            win.set_clipboard_text(self.job.saved_clipboard)  # undo our Ctrl+C

    def _finish(self) -> None:
        self.done = True
        self.win.destroy()
        self.on_close(self)


CHAT_ID, SCREEN_ID, CLIP_ID = 3, 4, 5


def _clipboard_watcher(history, stop: threading.Event, interval: float = 0.4) -> None:
    """Adds each new text copy to the history (polling is cheaper than a hidden window)."""
    from . import win
    last = win.clipboard_sequence()
    while not stop.wait(interval):
        sequence = win.clipboard_sequence()
        if sequence == last:
            continue
        last = sequence
        try:
            time.sleep(0.05)   # let the copying app finish writing every format
            if win.clipboard_is_private():
                continue
            text = win.get_clipboard_text()
            if text:
                history.add(text, win.foreground_app())
        except Exception:      # the clipboard is busy or holds no text: skip this copy
            continue


def _search_embedder():
    """The semantic-search model (aisearch's setting), loaded on first use."""
    from aisearch.config import load
    from aisearch.embedder import make_embedder
    embedder = make_embedder(load())
    return lambda texts, kind: embedder.encode(texts, kind=kind)


def _notify(title: str, body: str, tries: int = 10) -> None:
    """Show a notification through ainotify, which may still be starting at sign-in."""
    import json
    import os
    import urllib.request
    port = int(os.environ.get("AINOTIFY_PORT", "8766"))
    data = json.dumps({"title": title, "body": body, "level": "warning", "source": "aitext", "timeout": 30},
                      ensure_ascii=False).encode("utf-8")
    for _try in range(tries):
        request = urllib.request.Request(f"http://127.0.0.1:{port}/notify", data=data, method="POST",
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=2):
                return
        except OSError:
            time.sleep(3)


def run_daemon(config: LlmConfig, proof_key: str, translate_key: str, target: str | None,
               chat_key: str = "ctrl+alt+c", screen_key: str = "ctrl+alt+s",
               clip_key: str = "ctrl+alt+v", clipboard_history: bool = True) -> int:
    if sys.platform != "win32":
        raise RuntimeError("hotkeys runs on Windows. Use 'aitext proof' or 'aitext tr' elsewhere.")
    from . import win
    win.dpi_aware()   # before Tk starts, so screenshots and windows use the same pixels
    import tkinter as tk
    from . import assist, screen
    from .assist_ui import ChatWindow, ClipWindow, Countdown, ImageReader
    from .cliphistory import ClipHistory

    bindings = {PROOF_ID: win.parse_hotkey(proof_key), TRANSLATE_ID: win.parse_hotkey(translate_key),
                CHAT_ID: win.parse_hotkey(chat_key), SCREEN_ID: win.parse_hotkey(screen_key)}
    if clipboard_history:
        bindings[CLIP_ID] = win.parse_hotkey(clip_key)
    jobs: queue.Queue = queue.Queue()       # from the hotkey thread
    calls: queue.Queue = queue.Queue()      # from worker threads: run on the Tk thread
    root = tk.Tk()
    root.withdraw()
    windows: set = set()
    chat: list[ChatWindow] = []
    history = ClipHistory()
    embed_holder: list = []

    def background(fn, done) -> None:
        def work() -> None:
            try:
                result, error = fn(), None
            except Exception as exc:   # shown in the window
                result, error = None, str(exc)
            calls.put(lambda: done(result, error))
        threading.Thread(target=work, daemon=True).start()

    def embed(texts, kind):
        if not embed_holder:
            embed_holder.append(_search_embedder())
        return embed_holder[0](texts, kind)

    def grab_selection() -> str | None:
        """The selected text, leaving the clipboard as it was."""
        try:
            saved = win.get_clipboard_text()
            text = win.copy_selection()
            if text is not None and saved is not None:
                win.set_clipboard_text(saved)
            return text if text and text.strip() else None
        except RuntimeError:
            return None

    def on_hotkey(hotkey_id: int) -> None:  # hotkey thread
        if hotkey_id in (PROOF_ID, TRANSLATE_ID):
            mode = "proof" if hotkey_id == PROOF_ID else "translate"
            hwnd = win.foreground_window()
            try:
                saved = win.get_clipboard_text()
                text = win.copy_selection()
            except RuntimeError:
                saved, text = None, None
            jobs.put(("text", Job(mode, text if text and text.strip() else None, hwnd, saved)))
        elif hotkey_id == CHAT_ID:
            selection = grab_selection()
            try:
                shot = assist.png_base64(screen.capture().image)
            except Exception:
                shot = None
            jobs.put(("chat", selection, shot))
        elif hotkey_id == SCREEN_ID:
            win.wait_modifiers_released()
            jobs.put(("screen", screen.capture()))
        elif hotkey_id == CLIP_ID:
            jobs.put(("clip", win.foreground_window()))
        # From the desktop icons: nothing is selected, and the screen shows the desktop.
        elif hotkey_id == OPEN_CHAT_ID:
            jobs.put(("chat", None, None))
        elif hotkey_id == OPEN_SCREEN_ID:
            jobs.put(("screen later",))
        elif hotkey_id == OPEN_CLIP_ID:
            jobs.put(("clip", None))   # no window to paste into: picking copies

    def work(popup: Popup) -> None:  # worker thread
        try:
            result = run(popup.job.mode, popup.job.text, config, target=target)
            calls.put(lambda: popup.show_result(result, None))
        except Exception as error:  # show any failure in the popup
            message = str(error)
            calls.put(lambda: popup.show_result(None, message))

    def select(shot) -> None:  # Tk thread
        def picked(image) -> None:
            if image is not None:
                windows.add(ImageReader(root, image, config, background, on_close=windows.discard))
        screen.Selector(root, shot, picked)

    def open_job(job) -> None:  # Tk thread
        kind = job[0]
        if kind == "text":
            popup = Popup(tk, root, job[1], config, target, on_close=windows.discard)
            windows.add(popup)
            if job[1].text is not None:
                threading.Thread(target=work, args=(popup,), daemon=True).start()
        elif kind == "chat":
            if not chat:
                chat.append(ChatWindow(root, config, background, on_close=lambda w: None))
            chat[0].refresh(job[1], job[2])
        elif kind == "screen":
            select(job[1])
        elif kind == "screen later":
            # A few seconds to bring the window to read to the front, then the same as the key.
            Countdown(root, 5, lambda: select(screen.capture()))
        elif kind == "clip":
            windows.add(ClipWindow(root, history, job[1], embed, background, on_close=windows.discard))

    def pump() -> None:  # Tk thread
        while not jobs.empty():
            try:
                open_job(jobs.get())
            except Exception as error:   # one broken window must not stop the helper
                print(f"aitext: {error}", file=sys.stderr)
        while not calls.empty():
            try:
                calls.get()()
            except Exception as error:
                print(f"aitext: {error}", file=sys.stderr)
        root.after(50, pump)

    started = threading.Event()
    failure: list[str] = []
    thread_id: list[int] = []
    taken: list[int] = []

    def loop() -> None:
        try:
            win.hotkey_loop(bindings, on_hotkey,
                            ready=lambda tid, busy: (thread_id.append(tid), taken.extend(busy), started.set()))
        except RuntimeError as error:
            failure.append(str(error))
            started.set()

    threading.Thread(target=loop, daemon=True).start()
    started.wait()
    if failure:
        raise RuntimeError(failure[0])
    write_state(thread_id[0])   # for the desktop icons
    stop = threading.Event()
    if clipboard_history:
        threading.Thread(target=_clipboard_watcher, args=(history, stop), daemon=True).start()
    names = {PROOF_ID: _("Proofread {key}", key=proof_key), TRANSLATE_ID: _("Translate {key}", key=translate_key),
             CHAT_ID: _("Chat {key}", key=chat_key), SCREEN_ID: _("Screen text {key}", key=screen_key),
             CLIP_ID: _("Clipboard history {key}", key=clip_key)}
    keys = [names[i] for i in bindings if i not in taken]
    print(_("aitext: {hotkeys} ({model}). Ctrl+C to quit", hotkeys=" / ".join(keys), model=config.model))
    if taken:
        # Another program (often one that started first at sign-in) already has these keys.
        # The others work; say which are off and how to pick other keys.
        busy = " / ".join(names[i] for i in taken)
        print(_("aitext: another program already uses these keys, so they are off: {keys}", keys=busy))
        threading.Thread(target=_notify, daemon=True, args=(
            _("Some AI hotkeys are off"),
            _("Another program already uses {keys}. The other AI hotkeys work. To use other keys, set the "
              "user environment variables AISUITE_KEY_PROOF, _TRANSLATE, _CHAT, _SCREEN or _CLIP "
              "(e.g. ctrl+alt+j) and sign in again.", keys=busy))).start()
    # Tk swallows KeyboardInterrupt inside callbacks, so Ctrl+C asks the loop to quit instead.
    import signal
    signal.signal(signal.SIGINT, lambda *args: root.after(0, root.quit))
    root.after(50, pump)
    try:
        root.mainloop()
    finally:
        stop.set()
        clear_state()
        if thread_id:
            win.stop_hotkey_loop(thread_id[0])
    return 0

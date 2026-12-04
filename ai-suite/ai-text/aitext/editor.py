"""AI Editor: a plain editor for PowerShell, batch files, Python and text, with the local AI beside it.

Say what you want and the AI writes the code (or changes the part you selected); it explains code,
fixes it, runs it, and fixes it again from the error it printed. Nothing runs without asking.
"""

from __future__ import annotations

import locale
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont

from ailang import Messages

from .assist import plain_text
from .coding import (EDIT_PROMPT, EXPLAIN_PROMPT, FIX_PROMPT, KINDS, MAX_CODE, RAN, TEXT_PROMPT, WRITE_PROMPT,
                     fit, kind_for, output_encoding, prompt, risks, run_command, split_answer)
from .llm import LlmConfig, chat_messages

_ = Messages("aitext")

FONT = ("Yu Gothic UI", 10)
CODE_FONT = ("Consolas", 12)
MAX_OUTPUT = 6000     # characters of a run's output sent to the AI
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Colouring: comments and strings, per kind of file.
_PS_STRING = r"\"(?:`.|[^\"`])*\"|'(?:''|[^'])*'"
SYNTAX = {
    "powershell": re.compile(r"(?P<comment><#.*?#>|#[^\n]*)|(?P<string>" + _PS_STRING + ")", re.S),
    "python": re.compile(r"(?P<comment>#[^\n]*)|(?P<string>\"\"\".*?\"\"\"|'''.*?'''|\"(?:\\.|[^\"\\\n])*\""
                         r"|'(?:\\.|[^'\\\n])*')", re.S),
    "cmd": re.compile(r"(?P<comment>^[ \t]*@?(?:rem\b|::)[^\n]*)|(?P<string>\"[^\"\n]*\")", re.I | re.M),
}


def read_file(path: Path) -> tuple[str, str, bool, bool]:
    """(text, encoding, byte-order mark, CRLF line ends)."""
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        text, encoding, bom = data[3:].decode("utf-8", "replace"), "utf-8", True
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text, encoding, bom = data.decode("utf-16"), "utf-16", False
    else:
        try:
            text, encoding = data.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:   # Shift_JIS and other ANSI files from older Windows
            encoding = locale.getpreferredencoding(False)
            text = data.decode(encoding, "replace")
        bom = False
    return text.replace("\r\n", "\n"), encoding, bom, "\r\n" in text


def new_file_format(kind: str) -> tuple[str, bool]:
    """(encoding, BOM) for a new file: Windows PowerShell needs the BOM to read non-English text;
    cmd.exe reads batch files in the console's code page."""
    if kind == "powershell":
        return "utf-8", True
    if kind == "cmd" and sys.platform == "win32":
        return "oem", False
    return "utf-8", False


def encode(text: str, encoding: str, bom: bool, crlf: bool) -> bytes:
    if crlf:
        text = text.replace("\n", "\r\n")
    data = text.encode(encoding)        # UnicodeEncodeError: the caller saves as UTF-8 instead
    return (b"\xef\xbb\xbf" if bom else b"") + data


def scratch_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "aisuite" / "editor"


def documents_dir() -> Path:
    """Where Open and Save as start for a new file: Documents (also when OneDrive keeps it), not the
    folder the editor was started in (C:\\aisuite from the desktop icon)."""
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    onedrive = os.environ.get("OneDrive")
    for base in (home, Path(onedrive) if onedrive else None):
        if base and (base / "Documents").is_dir():
            return base / "Documents"
    return home


# Windows PowerShell prints each error with this line, also when the script goes on and ends with
# exit code 0.
PS_ERROR = re.compile(r"^\s*\+\s*FullyQualifiedErrorId\s*:", re.M)


def error_count(kind: str, output: str) -> int:
    """How many errors a run printed that its exit code doesn't show (PowerShell only)."""
    return len(PS_ERROR.findall(output)) if kind == "powershell" else 0


class Editor:
    def __init__(self, config: LlmConfig, path: Path | None = None) -> None:
        self.config = config
        self.calls: queue.Queue = queue.Queue()
        self.path: Path | None = None
        self.kind = "powershell"
        self.encoding, self.bom = new_file_format(self.kind)
        self.crlf = sys.platform == "win32"
        self.process: subprocess.Popen | None = None
        self.last_run: tuple[str, str, int] | None = None   # (code, output, exit code)
        self.busy_since: float | None = None
        self.busy_text = ""
        self._colour_job = None

        root = self.root = tk.Tk()
        scale = root.winfo_fpixels("1i") / 96
        root.geometry(f"{min(int(1100 * scale), root.winfo_screenwidth() - 40)}x"
                      f"{min(int(780 * scale), root.winfo_screenheight() - 80)}")
        root.protocol("WM_DELETE_WINDOW", self.quit)
        code_font = tkfont.Font(root=root, font=CODE_FONT)

        # The file and running it.
        bar = tk.Frame(root)
        bar.pack(fill="x", padx=8, pady=(8, 2))
        for label, command in ((_("New"), self.new), (_("Open"), self.open), (_("Save"), self.save),
                               (_("Save as"), self.save_as)):
            tk.Button(bar, text=label, font=FONT, command=command).pack(side="left", padx=(0, 4))
        tk.Label(bar, text=_("Kind:"), font=FONT).pack(side="left", padx=(12, 4))
        self.kind_box = ttk.Combobox(bar, state="readonly", width=24, font=FONT,
                                     values=[k.label for k in KINDS.values()])
        self.kind_box.pack(side="left")
        self.kind_box.bind("<<ComboboxSelected>>", lambda e: self._kind_picked())
        self.stop_button = tk.Button(bar, text=_("Stop"), font=FONT, command=self.stop, state="disabled")
        self.stop_button.pack(side="right")
        self.run_button = tk.Button(bar, text=_("Run (F5)"), font=FONT, command=self.run)
        self.run_button.pack(side="right", padx=4)

        # The AI.
        ask = tk.Frame(root)
        ask.pack(fill="x", padx=8, pady=(6, 0))
        tk.Label(ask, text=_("Ask the AI:"), font=FONT).pack(side="left")
        self.request = tk.Entry(ask, font=(FONT[0], 11), exportselection=False)
        self.request.pack(side="left", fill="x", expand=True, padx=6)
        self.request.bind("<Return>", lambda e: self.write())
        self.write_button = tk.Button(ask, text=_("Write / change"), font=FONT, command=self.write)
        self.write_button.pack(side="left")
        self.explain_button = tk.Button(ask, text=_("Explain"), font=FONT, command=self.explain)
        self.explain_button.pack(side="left", padx=4)
        self.fix_button = tk.Button(ask, text=_("Fix"), font=FONT, command=lambda: self.fix(False))
        self.fix_button.pack(side="left")
        tk.Label(root, text=_("e.g. \"list the files in Downloads older than 30 days\". Select part of the code "
                              "first to change only that part."),
                 font=(FONT[0], 9), foreground="#667085", anchor="w").pack(fill="x", padx=10)

        pane = tk.PanedWindow(root, orient="vertical", sashwidth=6)
        pane.pack(fill="both", expand=True, padx=8, pady=4)
        top = tk.Frame(pane)
        self.text = tk.Text(top, wrap="none", undo=True, maxundo=-1, font=code_font, exportselection=False,
                            inactiveselectbackground="#c7d7f5", tabs=(code_font.measure("    "),))
        ys = ttk.Scrollbar(top, orient="vertical", command=self.text.yview)
        xs = ttk.Scrollbar(top, orient="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        ys.pack(side="right", fill="y")
        xs.pack(side="bottom", fill="x")
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("comment", foreground="#3a7d44")
        self.text.tag_configure("string", foreground="#b45309")
        self.text.tag_configure("ai", background="#eef4ff")
        pane.add(top, height=int(430 * scale))

        bottom = tk.Frame(pane)
        head = tk.Frame(bottom)
        head.pack(fill="x")
        self.out_title = tk.Label(head, text=_("Output and the AI's notes"), font=(FONT[0], 10, "bold"), anchor="w")
        self.out_title.pack(side="left")
        tk.Button(head, text=_("Copy"), font=FONT, command=self.copy_output).pack(side="right")
        self.fix_run_button = tk.Button(head, text=_("Fix the error with AI"), font=FONT, state="disabled",
                                        command=lambda: self.fix(True))
        self.fix_run_button.pack(side="right", padx=4)
        self.output = tk.Text(bottom, height=6, wrap="char", font=(CODE_FONT[0], 10), state="disabled",
                              background="#f6f6f6", relief="flat")
        self.output.tag_configure("note", foreground="#1849a9")
        self.output.tag_configure("warn", foreground="#b42318")
        self.output.pack(fill="both", expand=True)
        pane.add(bottom)

        self.status = tk.Label(root, text="", font=(FONT[0], 9), anchor="w", foreground="#667085")
        self.status.pack(fill="x", padx=10, pady=(0, 6))

        for key, command in (("<Control-n>", self.new), ("<Control-o>", self.open), ("<Control-s>", self.save),
                             ("<Control-S>", self.save_as), ("<F5>", self.run), ("<Control-f>", self.find)):
            root.bind(key, lambda e, c=command: (c(), "break")[1])
        self.text.bind("<Tab>", self._tab)
        self.text.bind("<<Modified>>", lambda e: self._title())
        self.text.bind("<KeyRelease>", lambda e: (self._where(), self._colour_later()))
        self.text.bind("<ButtonRelease-1>", lambda e: self._where())

        if path and path.exists():
            self.load(path)
        else:
            self._set_kind(kind_for(path) if path else "powershell")
            self.path = path
            self._title()
        self._note(_("Write what you want in \"Ask the AI\" and press Enter: the AI writes the code here. "
                     "\"Explain\" tells you what code does; \"Fix\" looks for mistakes. "
                     "Nothing runs until you press Run."))
        self._where()
        root.after(50, self._pump)
        root.after(1000, self._tick)
        self.text.focus_set()

    # --- files ----------------------------------------------------------------------------------
    def _title(self) -> None:
        name = self.path.name if self.path else _("Untitled")
        star = "*" if self.text.edit_modified() else ""
        self.root.title(f"{star}{name} - {_('AI Editor')}")

    def _set_kind(self, kind: str) -> None:
        self.kind = kind
        self.kind_box.set(KINDS[kind].label)
        self.run_button.config(state="normal" if KINDS[kind].runnable else "disabled")
        self._colour()

    def _kind_picked(self) -> None:
        label = self.kind_box.get()
        kind = next(k.key for k in KINDS.values() if k.label == label)
        if not self.path:   # a new file is saved the way that kind needs
            self.encoding, self.bom = new_file_format(kind)
        self._set_kind(kind)

    def _unsaved_ok(self) -> bool:
        """True when nothing would be lost (saved, or the user chose)."""
        if not self.text.edit_modified():
            return True
        answer = messagebox.askyesnocancel(_("AI Editor"), _("Save the changes first?"), parent=self.root)
        if answer is None:
            return False
        return self.save() if answer else True

    def new(self) -> None:
        if not self._unsaved_ok():
            return
        self.path = None
        self.text.delete("1.0", "end")
        self.text.edit_reset()
        self.text.edit_modified(False)
        self._fresh_output()
        kind = self.kind
        self.encoding, self.bom = new_file_format(kind)
        self.crlf = sys.platform == "win32"
        self._set_kind(kind)
        self._title()

    def open(self) -> None:
        if not self._unsaved_ok():
            return
        name = filedialog.askopenfilename(parent=self.root, filetypes=self._filetypes(),
                                          initialdir=str(self.path.parent if self.path else documents_dir()))
        if name:
            self.load(Path(name))

    def load(self, path: Path) -> None:
        try:
            text, self.encoding, self.bom, self.crlf = read_file(path)
        except OSError as error:
            messagebox.showerror(_("AI Editor"), _("Can't open {path}: {error}", path=path, error=error), parent=self.root)
            return
        self.path = path
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.edit_reset()
        self.text.edit_modified(False)
        self._fresh_output()
        self._set_kind(kind_for(path))
        self._title()
        self.text.mark_set("insert", "1.0")
        self.status.config(text=str(path))

    def _filetypes(self) -> list[tuple[str, str]]:
        return [(_("Scripts and text"), "*.ps1 *.psm1 *.cmd *.bat *.py *.txt *.md *.json *.ini *.log *.csv *.xml"),
                (_("All files"), "*.*")]

    def save(self) -> bool:
        if not self.path:
            return self.save_as()
        text = self.text.get("1.0", "end-1c")
        try:
            data = encode(text, self.encoding, self.bom, self.crlf)
        except UnicodeEncodeError:   # characters the old code page can't hold
            self.encoding, self.bom = "utf-8", self.kind == "powershell"
            data = encode(text, self.encoding, self.bom, self.crlf)
        try:
            self.path.write_bytes(data)
        except OSError as error:
            messagebox.showerror(_("AI Editor"), _("Can't save {path}: {error}", path=self.path, error=error),
                                 parent=self.root)
            return False
        self.text.edit_modified(False)
        self._title()
        self.status.config(text=_("Saved: {path}", path=self.path))
        return True

    def save_as(self) -> bool:
        name = filedialog.asksaveasfilename(parent=self.root, defaultextension=KINDS[self.kind].ext,
                                            filetypes=self._filetypes(),
                                            initialdir=str(self.path.parent if self.path else documents_dir()),
                                            initialfile=self.path.name if self.path else
                                            _("script") + KINDS[self.kind].ext)
        if not name:
            return False
        self.path = Path(name)
        self._set_kind(kind_for(self.path))
        return self.save()

    def quit(self) -> None:
        if self._unsaved_ok():
            self.stop()
            self.root.destroy()

    # --- editing helpers ------------------------------------------------------------------------
    def _tab(self, event) -> str:
        self.text.insert("insert", "    ")
        return "break"

    def _where(self) -> None:
        line, column = self.text.index("insert").split(".")
        name = str(self.path) if self.path else _("Untitled")
        self.status.config(text=_("{name}   line {line}, column {column}   {encoding}   AI: {model}",
                                  name=name, line=line, column=int(column) + 1,
                                  encoding=self.encoding.upper() + (" BOM" if self.bom else ""),
                                  model=self.config.model))

    def find(self) -> None:
        word = simpledialog.askstring(_("Find"), _("Text to find:"), parent=self.root)
        if not word:
            return
        start = self.text.search(word, "insert+1c", nocase=True) or self.text.search(word, "1.0", nocase=True)
        if not start:
            self.status.config(text=_("Not found: {text}", text=word))
            return
        end = f"{start}+{len(word)}c"
        self.text.tag_remove("sel", "1.0", "end")
        self.text.tag_add("sel", start, end)
        self.text.mark_set("insert", end)
        self.text.see(start)

    def _colour_later(self) -> None:
        if self._colour_job:
            self.root.after_cancel(self._colour_job)
        self._colour_job = self.root.after(300, self._colour)

    def _colour(self) -> None:
        self._colour_job = None
        for tag in ("comment", "string"):
            self.text.tag_remove(tag, "1.0", "end")
        pattern = SYNTAX.get(self.kind)
        text = self.text.get("1.0", "end-1c")
        if not pattern or len(text) > 300_000:
            return
        for found in pattern.finditer(text):
            tag = found.lastgroup
            self.text.tag_add(tag, f"1.0+{found.start()}c", f"1.0+{found.end()}c")

    # --- the output pane ------------------------------------------------------------------------
    def _clear_output(self, title: str) -> None:
        self.out_title.config(text=title)
        self.output.config(state="normal")
        self.output.delete("1.0", "end")
        self.output.config(state="disabled")

    def _fresh_output(self) -> None:
        """A new or another file: the output and the AI's notes about the last one go."""
        self.last_run = None
        self.fix_run_button.config(state="disabled")
        self._clear_output(_("Output and the AI's notes"))

    def _write(self, text: str, tag: str = "") -> None:
        self.output.config(state="normal")
        self.output.insert("end", text, tag)
        self.output.config(state="disabled")
        self.output.see("end")

    def _note(self, text: str, tag: str = "note") -> None:
        self._write(text + "\n", tag)

    def copy_output(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.output.get("1.0", "end-1c"))
        self.status.config(text=_("Copied"))

    # --- the AI ---------------------------------------------------------------------------------
    def _target(self) -> tuple[str, str, str, bool]:
        """(start, end, code, whole file): the selection, else the whole file."""
        try:
            start, end = self.text.index("sel.first"), self.text.index("sel.last")
            return start, end, self.text.get(start, end), False
        except tk.TclError:
            return "1.0", "end-1c", self.text.get("1.0", "end-1c"), True

    def _busy(self, text: str | None) -> None:
        """Lock the AI buttons (and the code, which the answer will replace) while the AI works."""
        state = "disabled" if text else "normal"
        for button in (self.write_button, self.explain_button, self.fix_button):
            button.config(state=state)
        self.busy_since, self.busy_text = (time.monotonic(), text) if text else (None, "")
        self._tick(again=False)

    def _tick(self, again: bool = True) -> None:
        if self.busy_since is not None:
            seconds = int(time.monotonic() - self.busy_since)
            self.status.config(text=_("{what} {seconds} s", what=self.busy_text, seconds=seconds))
        if again:
            self.root.after(1000, self._tick)

    def _ask(self, text: str, done) -> None:
        def work() -> None:
            try:
                answer, error = chat_messages(self.config, [{"role": "user", "content": text}]), None
            except Exception as exc:   # shown in the output pane
                answer, error = None, str(exc)
            self.calls.put(lambda: done(answer, error))
        threading.Thread(target=work, daemon=True).start()

    def _too_long(self, code: str) -> bool:
        if len(code) <= MAX_CODE:
            return False
        self._clear_output(_("The AI's notes"))
        self._note(_("That is too long for the AI at once ({n} characters). Select a part (up to {max}) and try "
                     "again.", n=len(code), max=MAX_CODE), "warn")
        return True

    def _replace(self, start: str, end: str, code: str) -> None:
        self.text.config(state="normal")
        # One Ctrl+Z undoes the whole change: with automatic separators Tk would put one between
        # the delete and the insert, and the first Ctrl+Z would leave the editor empty.
        self.text.config(autoseparators=False)
        self.text.edit_separator()
        self.text.delete(start, end)
        self.text.insert(start, code)
        self.text.edit_separator()
        self.text.config(autoseparators=True)
        self.text.tag_remove("ai", "1.0", "end")
        self.text.tag_add("ai", start, f"{start}+{len(code)}c")
        self.text.edit_modified(True)
        self._title()
        self._colour()

    def write(self) -> None:
        request = self.request.get().strip()
        if not request or self.busy_since is not None:
            return
        start, end, code, whole = self._target()
        kind = KINDS[self.kind]
        if code.strip():
            if self._too_long(code):
                return
            text = prompt(EDIT_PROMPT, kind=kind.prompt, code=code, request=request)
        elif self.kind == "text":
            text = prompt(TEXT_PROMPT, request=request)
        else:
            text = prompt(WRITE_PROMPT, kind=kind.prompt, request=request)
            start = end = self.text.index("insert")
        self.text.config(state="disabled")
        self._busy(_("The AI is writing… ({model})", model=self.config.model))

        def done(answer, error) -> None:
            self.text.config(state="normal")
            self._busy(None)
            self._clear_output(_("The AI's notes"))
            if error:
                self._note(_("Error: {error}", error=error), "warn")
                return
            new, notes = split_answer(answer)
            if new is None:   # no code came back: show the answer, change nothing
                self._note(plain_text(answer))
                return
            self._replace(start, end, fit(new, code))
            self.request.delete(0, "end")
            self._note(plain_text(notes) or _("Done."))
            self._note(_("The AI's code is shaded blue. Ctrl+Z puts back what was there."))
            self._warn_risks(new)
            self.status.config(text=_("Done ({model})", model=self.config.model))
        self._ask(text, done)

    def explain(self) -> None:
        if self.busy_since is not None:
            return
        _start, _end, code, whole = self._target()
        if not code.strip() or self._too_long(code):
            return
        self._busy(_("The AI is reading the code… ({model})", model=self.config.model))

        def done(answer, error) -> None:
            self._busy(None)
            self._clear_output(_("What the code does"))
            self._note(_("Error: {error}", error=error) if error else plain_text(answer), "warn" if error else "")
            self._warn_risks(code)
            self.status.config(text=_("Done ({model})", model=self.config.model))
        self._ask(prompt(EXPLAIN_PROMPT, kind=KINDS[self.kind].prompt, code=code), done)

    def fix(self, from_run: bool) -> None:
        if self.busy_since is not None:
            return
        if from_run and self.last_run:
            code, output, exit_code = self.last_run
            start, end, whole = "1.0", "end-1c", True
            if code != self.text.get("1.0", "end-1c"):
                code = self.text.get("1.0", "end-1c")   # changed since the run: fix what is there now
            ran = RAN.format(code=exit_code, output=output[-MAX_OUTPUT:])
        else:
            start, end, code, whole = self._target()
            ran = ""
        if not code.strip() or self._too_long(code):
            return
        self.text.config(state="disabled")
        self._busy(_("The AI is looking for mistakes… ({model})", model=self.config.model))

        def done(answer, error) -> None:
            self.text.config(state="normal")
            self._busy(None)
            self._clear_output(_("The AI's notes"))
            if error:
                self._note(_("Error: {error}", error=error), "warn")
                return
            new, notes = split_answer(answer)
            if new is None:
                self._note(plain_text(answer))
                return
            if new.strip() != code.strip():
                self._replace(start, end, fit(new, code))
                self._note(plain_text(notes) or _("Fixed."))
                self._note(_("The AI's code is shaded blue. Ctrl+Z puts back what was there."))
            else:
                self._note(plain_text(notes) or _("The AI found nothing to fix."))
            self._warn_risks(new)
            self.status.config(text=_("Done ({model})", model=self.config.model))
        self._ask(prompt(FIX_PROMPT, kind=KINDS[self.kind].prompt, code=code, ran=ran), done)

    def _warn_risks(self, code: str) -> None:
        found = risks(code)
        if found:
            self._note(_("Careful: this code {what}. Read it before you run it.", what=_(", ").join(found)), "warn")

    # --- running --------------------------------------------------------------------------------
    def run(self) -> None:
        if self.process or not KINDS[self.kind].runnable:
            return
        code = self.text.get("1.0", "end-1c")
        if not code.strip():
            return
        message = _("Run this {kind} now?", kind=KINDS[self.kind].label)
        if self.path and self.text.edit_modified():
            message += "\n" + _("It is saved first.")
        message += "\n\n" + _("Code the AI wrote can be wrong. If you aren't sure what it does, press \"Explain\" first.")
        found = risks(code)
        if found:
            message += "\n\n" + _("Careful: this code {what}. Read it before you run it.", what=_(", ").join(found))
        if not messagebox.askyesno(_("Run"), message, icon="warning" if found else "question", parent=self.root):
            return
        if self.path:
            if self.text.edit_modified() and not self.save():
                return
            path, folder = self.path, self.path.parent
        else:   # not saved yet: run a copy
            folder = Path.home()
            path = scratch_dir() / ("untitled" + KINDS[self.kind].ext)
            path.parent.mkdir(parents=True, exist_ok=True)
            encoding, bom = new_file_format(self.kind)
            try:
                path.write_bytes(encode(code, encoding, bom, True))
            except UnicodeEncodeError:
                path.write_bytes(encode(code, "utf-8", self.kind == "powershell", True))
        command = run_command(path, self.kind)
        environment = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        try:
            self.process = subprocess.Popen(command, cwd=str(folder), stdin=subprocess.DEVNULL,
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            creationflags=HIDDEN, env=environment)
        except OSError as error:
            self._clear_output(_("Output"))
            self._note(_("Error: {error}", error=error), "warn")
            return
        self._clear_output(_("Output: {name}", name=path.name))
        self.run_button.config(state="disabled")
        self.stop_button.config(state="normal")
        self.fix_run_button.config(state="disabled")
        self.status.config(text=_("Running… (the program can't ask for input here)"))
        threading.Thread(target=self._read_output, args=(self.process, code, output_encoding(self.kind)),
                         daemon=True).start()

    def _read_output(self, process: subprocess.Popen, code: str, encoding: str) -> None:
        kept: list[str] = []
        for raw in iter(process.stdout.readline, b""):
            line = raw.decode(encoding, "replace").replace("\r\n", "\n")
            kept.append(line)
            self.calls.put(lambda line=line: self._write(line))
        exit_code = process.wait()
        output = "".join(kept)
        self.calls.put(lambda: self._finished(code, output, exit_code))

    def _finished(self, code: str, output: str, exit_code: int) -> None:
        self.process = None
        self.run_button.config(state="normal")
        self.stop_button.config(state="disabled")
        self.last_run = (code, output, exit_code)
        self.fix_run_button.config(state="normal")
        errors = error_count(self.kind, output)
        if exit_code == 0 and errors:
            self._note("\n" + _("It went on, but {n} error(s) came up, so what it printed may be wrong. "
                                "\"Fix the error with AI\" sends the code and this output to the AI.", n=errors),
                       "warn")
            self.status.config(text=_("Finished with {n} error(s).", n=errors))
        elif exit_code == 0:
            self._note("\n" + _("Finished."))
            self.status.config(text=_("Finished."))
        else:
            self._note("\n" + _("Ended with exit code {code}. \"Fix the error with AI\" sends the code and this "
                                "output to the AI.", code=exit_code), "warn")
            self.status.config(text=_("Ended with exit code {code}.", code=exit_code))

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            if sys.platform == "win32":   # the whole tree: a script may have started other programs
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.process.pid)], capture_output=True,
                               creationflags=HIDDEN)
            else:
                self.process.kill()

    def _pump(self) -> None:
        while not self.calls.empty():
            self.calls.get()()
        self.root.after(50, self._pump)

    def run_window(self) -> int:
        self.root.mainloop()
        return 0


def run_editor(config: LlmConfig, path: str | None = None) -> int:
    if sys.platform == "win32":
        from . import win
        win.dpi_aware()
    return Editor(config, Path(path) if path else None).run_window()

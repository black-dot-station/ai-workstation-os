"""AI Explorer: browse folders, find files by what they are about, and let the AI summarise a
file or answer questions about it. Everything runs on this PC (aisearch's index and the local LLM).
"""

from __future__ import annotations

import json
import os
import queue
import stat
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk

from ailang import Messages, language_name

from . import assist
from .llm import LlmConfig, chat_messages

_ = Messages("aitext")

FONT = ("Yu Gothic UI", 11)
MAX_CHARS = 5000          # of a file's text sent to the model (its context is 8192 tokens)
MAX_ENTRIES = 3000        # a folder lists at most this many items
IMAGES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"}

SUMMARY_PROMPT = ("Summarise this file in {language} in 3 to 5 short bullet points: what it is, and what "
                  "matters in it. File name: {name}\n\n{text}")
QUESTION_PROMPT = ("Answer the question in {language}, using only this file's text. If the text doesn't "
                   "contain the answer, say so.\n\nFile name: {name}\n\n{text}\n\nQuestion: {question}")
FOLDER_PROMPT = ("From the names of the files and folders in it, say briefly in {language} (2 to 4 sentences) "
                 "what this folder seems to contain and what it is for. Folder: {name}\n\n{names}")
IMAGE_QUESTION = "Answer in {language} about this image. Question: {question}"


def places() -> list[tuple[str, Path]]:
    """The usual folders, then the drives."""
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    onedrive = os.environ.get("OneDrive")
    found = []
    for label, name in ((_("Desktop"), "Desktop"), (_("Documents"), "Documents"), (_("Downloads"), "Downloads"),
                        (_("Pictures"), "Pictures"), (_("Music"), "Music"), (_("Videos"), "Videos")):
        for base in (home, Path(onedrive) if onedrive else None):
            if base and (base / name).is_dir():
                found.append((label, base / name))
                break
    if sys.platform == "win32":
        for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            drive = Path(f"{letter}:\\")
            if os.path.exists(drive):
                found.append((f"{letter}:", drive))
    else:
        found.append(("/", Path("/")))
    return found


def _hidden(entry: os.DirEntry) -> bool:
    if entry.name.startswith(("$", "~$")):
        return True
    try:
        attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return True
    return bool(attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM)) if attributes else \
        entry.name.startswith(".")


def list_folder(folder: Path) -> list[tuple[Path, bool, float, int]]:
    """(path, is folder, modified, size): folders first, then files, by name; hidden ones left out."""
    items = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if _hidden(entry):
                continue
            try:
                is_dir = entry.is_dir()
                info = entry.stat()
            except OSError:
                continue
            items.append((Path(entry.path), is_dir, info.st_mtime, 0 if is_dir else info.st_size))
            if len(items) >= MAX_ENTRIES:
                break
    items.sort(key=lambda item: (not item[1], item[0].name.lower()))
    return items


def human_size(size: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def file_text(path: Path) -> tuple[str | None, bool]:
    """The file's text for the model, and whether it was cut short."""
    from aisearch.extract import extract_text
    text = extract_text(path)
    if not text:
        return None, False
    return text[:MAX_CHARS], len(text) > MAX_CHARS


def search(query: str, limit: int = 40) -> list[dict]:
    """aisearch's meaning search: [{"path", "score", "snippet"}]."""
    url = f"{assist.search_url()}/search?" + urllib.parse.urlencode({"q": query, "limit": limit})
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            return json.loads(response.read().decode("utf-8")).get("hits", [])
    except urllib.error.HTTPError as error:
        raise RuntimeError(_("Search server error {code}: {detail}",
                             code=error.code, detail=error.read().decode("utf-8", "replace")[:200]))
    except urllib.error.URLError:
        raise RuntimeError(_("The meaning search isn't running yet. Wait a minute after signing in, or restart the PC."))


def image_b64(path: Path) -> str:
    from PIL import Image
    with Image.open(path) as image:
        return assist.png_base64(image)


class Explorer:
    def __init__(self, config: LlmConfig, start: Path | None = None, pick: Path | None = None) -> None:
        self.config = config
        self.calls: queue.Queue = queue.Queue()
        self.folder: Path | None = None
        self.history: list[Path] = []
        self.rows: dict[str, dict] = {}     # tree item -> {"path", "dir", "snippet"}
        self.busy = False
        self.answer_about: Path | None = None   # the file or folder the answer box is about

        root = self.root = tk.Tk()
        root.title(_("AI Explorer"))
        scale = root.winfo_fpixels("1i") / 96
        width, height = int(1120 * scale), int(700 * scale)
        root.geometry(f"{min(width, root.winfo_screenwidth() - 40)}x{min(height, root.winfo_screenheight() - 80)}")
        style = ttk.Style(root)
        measure = tkfont.Font(root=root, font=FONT)
        line = measure.metrics("linespace")
        style.configure("Treeview", font=FONT, rowheight=int(line * 1.5))
        style.configure("Treeview.Heading", font=FONT)

        # Top: back, up, the folder, and the meaning search.
        top = tk.Frame(root)
        top.pack(fill="x", padx=10, pady=(10, 4))
        tk.Button(top, text=_("Back"), font=FONT, command=self.back).pack(side="left")
        tk.Button(top, text=_("Up"), font=FONT, command=self.up).pack(side="left", padx=(4, 8))
        self.path_var = tk.StringVar()
        path_entry = tk.Entry(top, textvariable=self.path_var, font=FONT)
        path_entry.pack(side="left", fill="x", expand=True)
        path_entry.bind("<Return>", lambda e: self.go(Path(self.path_var.get().strip().strip('"').strip())))
        search_bar = tk.Frame(root)
        search_bar.pack(fill="x", padx=10, pady=(0, 6))
        tk.Label(search_bar, text=_("Search by meaning:"), font=FONT).pack(side="left")
        self.query = tk.StringVar()
        query_entry = tk.Entry(search_bar, textvariable=self.query, font=FONT)
        query_entry.pack(side="left", fill="x", expand=True, padx=6)
        query_entry.bind("<Return>", lambda e: self.search())
        tk.Button(search_bar, text=_("Search"), font=FONT, command=self.search).pack(side="left")
        tk.Label(root, text=_("e.g. \"the quote we sent last spring\", \"photos of the cat\" (words in another "
                              "language find it too)"),
                 font=(FONT[0], 9), foreground="#667085", anchor="w").pack(fill="x", padx=12)

        body = tk.PanedWindow(root, orient="horizontal", sashwidth=6)
        body.pack(fill="both", expand=True, padx=10, pady=6)

        # Left: the usual folders and the drives.
        self.places = tk.Listbox(body, font=FONT, activestyle="none", exportselection=False)
        self.place_paths = []
        for label, path in places():
            self.places.insert("end", label)
            self.place_paths.append(path)
        # On release, not on a change of selection: clicking the same place again goes back to it.
        self.places.bind("<ButtonRelease-1>", self._place_picked)
        self.places.bind("<Return>", self._place_picked)
        body.add(self.places, width=int(150 * scale))

        # Middle: the folder's items, or the search results.
        middle = tk.Frame(body)
        self.tree = ttk.Treeview(middle, columns=("info", "more"), selectmode="browse")
        self.tree.column("#0", width=int(300 * scale))
        self.tree.column("info", width=measure.measure("2026-12-31 23:59") + 24, anchor="w")
        self.tree.column("more", width=measure.measure("999.9 MB") + 24, anchor="e")
        scroll = ttk.Scrollbar(middle, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._selected())
        self.tree.bind("<Double-Button-1>", lambda e: self.open_selected())
        self.tree.bind("<Return>", lambda e: self.open_selected())
        self.tree.bind("<BackSpace>", lambda e: self.back())
        body.add(middle, width=int(520 * scale))

        # Right: the AI.
        side = tk.Frame(body)
        self.name = tk.Label(side, text="", font=(FONT[0], 12, "bold"), anchor="w", justify="left",
                             wraplength=int(380 * scale))
        self.name.pack(fill="x")
        self.detail = tk.Label(side, text="", font=(FONT[0], 9), foreground="#667085", anchor="w", justify="left",
                               wraplength=int(380 * scale))
        self.detail.pack(fill="x")
        buttons = tk.Frame(side)
        buttons.pack(fill="x", pady=6)
        self.summary_button = tk.Button(buttons, text=_("Summarise"), font=FONT, command=self.summarise)
        self.summary_button.pack(side="left")
        self.similar_button = tk.Button(buttons, text=_("Similar files"), font=FONT, command=self.similar)
        self.similar_button.pack(side="left", padx=4)
        tk.Button(buttons, text=_("Open"), font=FONT, command=self.open_selected).pack(side="left")
        tk.Button(buttons, text=_("Show in folder"), font=FONT, command=self.show_in_folder).pack(side="left", padx=4)
        self.ask_label = tk.Label(side, text="", font=FONT, anchor="w")
        self.ask_label.pack(fill="x", pady=(6, 0))
        ask = tk.Frame(side)
        ask.pack(fill="x")
        self.question = tk.Entry(ask, font=FONT)
        self.question.pack(side="left", fill="x", expand=True)
        self.question.bind("<Return>", lambda e: self.ask())
        self.ask_button = tk.Button(ask, text=_("Ask"), font=FONT, command=self.ask)
        self.ask_button.pack(side="left", padx=(4, 0))
        self.answer = tk.Text(side, height=8, wrap="char", font=FONT, relief="flat", background="#f6f6f6",
                              state="disabled")
        self.answer.tag_configure("note", foreground="#667085")
        self.answer.tag_configure("link", foreground="#1570ef", underline=True)
        self.answer.tag_bind("link", "<Button-1>", self._link)
        self.answer.tag_bind("link", "<Enter>", lambda e: self.answer.config(cursor="hand2"))
        self.answer.tag_bind("link", "<Leave>", lambda e: self.answer.config(cursor=""))
        self.answer.pack(fill="both", expand=True, pady=(6, 0))
        body.add(side)

        self.status = tk.Label(root, text="", font=(FONT[0], 9), anchor="w", foreground="#667085")
        self.status.pack(fill="x", padx=10, pady=(0, 6))
        self.root.after(50, self._pump)

        home = Path(os.environ.get("USERPROFILE") or Path.home())
        default = next((p for label, p in places() if p.name == "Documents"), home)
        self.go(start or default, remember=False)
        self._selected()
        query_entry.focus_set()
        if pick:   # from the right-click menu: that file, summarised
            self.reveal(pick)
            if self.current():
                self.summarise()

    # --- the list -------------------------------------------------------------------------------
    def go(self, folder: Path, remember: bool = True) -> None:
        try:
            items = list_folder(folder)
        except OSError as error:
            self.status.config(text=_("Can't open {path}: {error}", path=folder, error=error.strerror or error))
            return
        if remember and self.folder and self.folder != folder:
            self.history.append(self.folder)
        self.folder = folder
        self.path_var.set(str(folder))
        self._columns(_("Modified"), _("Size"))
        self.rows.clear()
        self.tree.delete(*self.tree.get_children())
        for path, is_dir, modified, size in items:
            item = self.tree.insert("", "end", text=path.name, values=(
                time.strftime("%Y-%m-%d %H:%M", time.localtime(modified)), _("Folder") if is_dir else human_size(size)))
            self.rows[item] = {"path": path, "dir": is_dir, "snippet": ""}
        note = _("{n} items", n=len(items))
        if len(items) >= MAX_ENTRIES:
            note += " " + _("(only the first {n})", n=MAX_ENTRIES)
        self.status.config(text=note)
        self._selected()

    def _columns(self, info: str, more: str) -> None:
        self.tree.heading("#0", text=_("Name"))
        self.tree.heading("info", text=info)
        self.tree.heading("more", text=more)

    def back(self) -> None:
        if self.history:
            self.go(self.history.pop(), remember=False)

    def up(self) -> None:
        if self.folder and self.folder.parent != self.folder:
            self.go(self.folder.parent)

    def _place_picked(self, event) -> None:
        picked = self.places.curselection()
        if picked:
            self.go(self.place_paths[picked[0]])

    def current(self) -> dict | None:
        selected = self.tree.selection()
        return self.rows.get(selected[0]) if selected else None

    def open_selected(self) -> None:
        row = self.current()
        if not row:
            return
        if row["dir"]:
            self.go(row["path"])
        elif row["path"].exists():
            os.startfile(row["path"])   # noqa: S606  the user picked the file

    def show_in_folder(self) -> None:
        row = self.current()
        if row:
            self.reveal(row["path"])

    def reveal(self, path: Path) -> None:
        """Go to the file's folder and select it."""
        self.go(path.parent)
        for item, row in self.rows.items():
            if row["path"] == path:
                self.tree.selection_set(item)
                self.tree.see(item)
                break

    def _selected(self) -> None:
        row = self.current()
        # A summary or answer about one file or folder goes when something else is picked. An answer
        # from all the files stays: following a file it cites must not wipe it.
        if self.answer_about is not None and (not row or row["path"] != self.answer_about):
            self.answer_about = None
            self.answer_clear()
        if not row:
            self.name.config(text=_("Nothing selected"))
            self.detail.config(text=_("Pick a file to summarise it or ask about it. With nothing picked, "
                                      "questions are answered from all your indexed files."))
            self.ask_label.config(text=_("Ask about your files:"))
            self.summary_button.config(state="disabled")
            self.similar_button.config(state="disabled")
            return
        path = row["path"]
        self.name.config(text=path.name)
        self.detail.config(text=str(path.parent) + (f"\n{row['snippet']}" if row["snippet"] else ""))
        self.ask_label.config(text=_("Ask about this folder's contents:") if row["dir"] else _("Ask about this file:"))
        self.summary_button.config(state="normal")
        self.similar_button.config(state="disabled" if row["dir"] or path.suffix.lower() in IMAGES else "normal")

    # --- the AI ---------------------------------------------------------------------------------
    def background(self, message: str, fn, done) -> None:
        if self.busy:
            return
        self.busy = True
        self.status.config(text=message)
        for button in (self.summary_button, self.ask_button, self.similar_button):
            button.config(state="disabled")

        def work() -> None:
            try:
                result, error = fn(), None
            except Exception as exc:   # shown in the window
                result, error = None, str(exc)
            self.calls.put(lambda: self._finished(done, result, error))
        threading.Thread(target=work, daemon=True).start()

    def _finished(self, done, result, error) -> None:
        self.busy = False
        self.ask_button.config(state="normal")
        self._restore_buttons()
        if error:
            self.status.config(text=_("Error: {error}", error=error))
            return
        self.status.config(text=_("Done ({model})", model=self.config.model))
        done(result)

    def _restore_buttons(self) -> None:
        row = self.current()
        self.summary_button.config(state="normal" if row else "disabled")
        self.similar_button.config(state="normal" if row and not row["dir"]
                                   and row["path"].suffix.lower() not in IMAGES else "disabled")

    def answer_clear(self) -> None:
        self.answer.config(state="normal")
        self.answer.delete("1.0", "end")
        self.answer.config(state="disabled")

    def write(self, text: str, tag: str = "") -> None:
        self.answer.config(state="normal")
        self.answer.insert("end", text, tag)
        self.answer.config(state="disabled")
        self.answer.see("end")

    def _link(self, event) -> None:
        index = self.answer.index(f"@{event.x},{event.y}")
        for start, end in zip(*[iter(self.answer.tag_ranges("link"))] * 2):
            if self.answer.compare(start, "<=", index) and self.answer.compare(index, "<", end):
                self.reveal(Path(self.answer.get(start, end)))
                return

    def _ask_model(self, prompt: str, image: str | None = None) -> str:
        message: dict = {"role": "user", "content": prompt}
        if image:
            message["images"] = [image]
        return chat_messages(self.config, [message])

    def summarise(self) -> None:
        row = self.current()
        if not row:
            return
        path, language = row["path"], language_name()

        def work() -> str:
            if row["dir"]:
                names = "\n".join(p.name + ("/" if d else "") for p, d, _m, _s in list_folder(path)[:150])
                if not names:
                    return _("This folder is empty.")
                return self._ask_model(FOLDER_PROMPT.format(language=language, name=path.name, names=names))
            if path.suffix.lower() in IMAGES:
                return assist.read_image(self.config, image_b64(path), "explain")
            text, cut = file_text(path)
            if not text:
                return _("This file has no text the AI can read.")
            summary = self._ask_model(SUMMARY_PROMPT.format(language=language, name=path.name, text=text))
            return summary + ("\n\n" + _("(A long file: this is about its first part.)") if cut else "")

        self.answer_clear()
        self.answer_about = path
        def done(summary: str) -> None:
            if self.answer_about == path:   # not if something else was picked meanwhile
                self.write(assist.plain_text(summary) + "\n\n")
        self.background(_("Summarising… ({model})", model=self.config.model), work, done)

    def ask(self) -> None:
        question = self.question.get().strip()
        if not question:
            return
        row, language = self.current(), language_name()

        def work():
            if not row:
                return assist.ask_files(self.config, question)
            path = row["path"]
            if row["dir"]:
                names = "\n".join(p.name + ("/" if d else "") for p, d, _m, _s in list_folder(path)[:150])
                text = _("Files and folders in it:") + "\n" + names
                return self._ask_model(QUESTION_PROMPT.format(language=language, name=path.name, text=text,
                                                              question=question)), []
            if path.suffix.lower() in IMAGES:
                return self._ask_model(IMAGE_QUESTION.format(language=language, question=question),
                                       image_b64(path)), []
            text, _cut = file_text(path)
            if not text:
                return _("This file has no text the AI can read."), []
            return self._ask_model(QUESTION_PROMPT.format(language=language, name=path.name, text=text,
                                                          question=question)), []

        def done(result) -> None:
            answer, sources = result
            self.write(_("Q: {question}", question=question) + "\n", "note")
            self.write(assist.plain_text(answer) + "\n")
            for n, source in sources:
                self.write(f"  [{n}] ", "note")
                self.write(source, "link")
                self.write("\n")
            self.write("\n")

        self.question.delete(0, "end")
        # About this file or folder; asked of all the files, the answer stays while its sources are followed.
        self.answer_about = row["path"] if row else None
        self.background(_("Thinking… ({model})", model=self.config.model), work, done)

    def search(self) -> None:
        query = self.query.get().strip()
        if query:
            self.background(_("Searching by meaning…"), lambda: search(query),
                            lambda hits: self.show_hits(hits, _("Results for \"{query}\"", query=query)))

    def similar(self) -> None:
        row = self.current()
        if not row or row["dir"]:
            return
        path = row["path"]

        def work():
            text, _cut = file_text(path)
            if not text:
                raise RuntimeError(_("This file has no text the AI can read."))
            return [h for h in search(text[:600]) if Path(h["path"]) != path]

        self.background(_("Searching by meaning…"), work,
                        lambda hits: self.show_hits(hits, _("Files like {name}", name=path.name)))

    def show_hits(self, hits: list[dict], title: str) -> None:
        if self.folder:
            self.history.append(self.folder)
        self.folder = None
        self.path_var.set(title)
        self._columns(_("Folder"), _("Match"))
        self.rows.clear()
        self.tree.delete(*self.tree.get_children())
        seen = set()
        for hit in hits:
            path = Path(hit["path"])
            if path in seen:
                continue
            seen.add(path)
            item = self.tree.insert("", "end", text=path.name,
                                    values=(str(path.parent), f"{round(hit['score'] * 100)}%"))
            self.rows[item] = {"path": path, "dir": False, "snippet": hit.get("snippet", "")}
        self.status.config(text=_("{n} files found", n=len(seen)) if seen else
                           _("Nothing found. The files are indexed every night at 3:00; new files may not be in yet."))
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children[0])
            self.tree.focus(children[0])
        self._selected()

    def _pump(self) -> None:
        while not self.calls.empty():
            self.calls.get()()
        self.root.after(50, self._pump)

    def run(self) -> int:
        self.root.mainloop()
        return 0


def run_explorer(config: LlmConfig, start: str | None = None) -> int:
    if sys.platform == "win32":
        from . import win
        win.dpi_aware()
    path = Path(start) if start else None
    # A file or folder given (the right-click menu): show it in its folder and summarise it.
    if path and (path.is_file() or (path.is_dir() and path.parent != path)):
        return Explorer(config, path.parent, pick=path).run()
    return Explorer(config, path).run()

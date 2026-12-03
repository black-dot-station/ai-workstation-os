"""Screenshots and picking a part of the screen (Windows)."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass

from ailang import Messages

_ = Messages("aitext")

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77


@dataclass
class Shot:
    image: object        # Pillow image of every monitor
    left: int            # where the image's (0, 0) is on the virtual screen
    top: int


def capture() -> Shot:
    from PIL import ImageGrab

    metrics = ctypes.WinDLL("user32").GetSystemMetrics
    return Shot(ImageGrab.grab(all_screens=True), metrics(SM_XVIRTUALSCREEN), metrics(SM_YVIRTUALSCREEN))


class Selector:
    """Covers every monitor with the screenshot; drag a box, Enter for the whole screen, Esc to cancel.

    on_done(image or None) runs on the Tk thread."""

    def __init__(self, root, shot: Shot, on_done) -> None:
        import tkinter as tk
        from PIL import ImageEnhance, ImageTk

        self.shot, self.on_done = shot, on_done
        self.start: tuple[int, int] | None = None
        self.rect = None
        win = self.win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        width, height = shot.image.size
        win.geometry(f"{width}x{height}+{shot.left}+{shot.top}")
        # A slightly dimmed screen shows that picking has started.
        self.photo = ImageTk.PhotoImage(ImageEnhance.Brightness(shot.image).enhance(0.75))
        canvas = self.canvas = tk.Canvas(win, width=width, height=height, highlightthickness=0, cursor="crosshair")
        canvas.pack()
        canvas.create_image(0, 0, image=self.photo, anchor="nw")
        canvas.create_text(20, 20, anchor="nw", fill="white", font=("Yu Gothic UI", 14, "bold"),
                           text=_("Drag a box around the part to read (Enter: the whole screen, Esc: cancel)"))
        canvas.bind("<ButtonPress-1>", self.press)
        canvas.bind("<B1-Motion>", self.drag)
        canvas.bind("<ButtonRelease-1>", self.release)
        win.bind("<Escape>", lambda e: self.finish(None))
        win.bind("<Return>", lambda e: self.finish(self.shot.image))
        win.focus_force()

    def press(self, event) -> None:
        self.start = (event.x, event.y)
        self.rect = self.canvas.create_rectangle(event.x, event.y, event.x, event.y, outline="#ff3b30", width=2)

    def drag(self, event) -> None:
        if self.start and self.rect:
            self.canvas.coords(self.rect, *self.start, event.x, event.y)

    def release(self, event) -> None:
        if not self.start:
            return
        x0, y0 = self.start
        box = (min(x0, event.x), min(y0, event.y), max(x0, event.x), max(y0, event.y))
        if box[2] - box[0] < 8 or box[3] - box[1] < 8:   # a click, not a box
            self.finish(None)
            return
        self.finish(self.shot.image.crop(box))

    def finish(self, image) -> None:
        self.win.destroy()
        self.on_done(image)

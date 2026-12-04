"""Draw the AI suite's desktop icons (ai-suite/windows/icons/*.ico).

Simple shapes on a coloured rounded square, drawn large and shrunk so the edges are smooth.
Run from the repository root with a Python that has Pillow:  python tools/dev/make-ai-icons.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BIG = 1024
SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
WHITE = (255, 255, 255, 255)
BOLD_FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/segoeuib.ttf",
              "C:/Windows/Fonts/arialbd.ttf"]


def base(color: str) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGBA", (BIG, BIG), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((40, 40, BIG - 40, BIG - 40), radius=210, fill=color)
    return image, draw


def bold(size: int) -> ImageFont.FreeTypeFont:
    for path in BOLD_FONTS:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    raise SystemExit("no bold font found")


def guide() -> Image.Image:      # "AI" and a sparkle: what the AI can do
    image, draw = base("#7c3aed")
    draw.text((470, 560), "AI", font=bold(430), fill=WHITE, anchor="mm")
    cx, cy, r = 780, 250, 130
    draw.polygon([(cx, cy - r), (cx + 32, cy - 32), (cx + r, cy), (cx + 32, cy + 32),
                  (cx, cy + r), (cx - 32, cy + 32), (cx - r, cy), (cx - 32, cy - 32)], fill=WHITE)
    return image


def chat() -> Image.Image:       # a speech bubble
    image, draw = base("#2563eb")
    draw.rounded_rectangle((200, 230, 824, 690), radius=150, fill=WHITE)
    draw.polygon([(320, 640), (300, 840), (480, 680)], fill=WHITE)
    for x in (360, 512, 664):
        draw.ellipse((x - 48, 412, x + 48, 508), fill="#2563eb")
    return image


def screen() -> Image.Image:     # a dashed selection around a letter
    image, draw = base("#0d9488")
    left, top, right, bottom, w = 210, 210, 814, 814, 44
    for x in range(left, right, 120):                       # dashes along the edges
        draw.rectangle((x, top, min(x + 70, right), top + w), fill=WHITE)
        draw.rectangle((x, bottom - w, min(x + 70, right), bottom), fill=WHITE)
    for y in range(top, bottom, 120):
        draw.rectangle((left, y, left + w, min(y + 70, bottom)), fill=WHITE)
        draw.rectangle((right - w, y, right, min(y + 70, bottom)), fill=WHITE)
    draw.text((512, 530), "A", font=bold(400), fill=WHITE, anchor="mm")
    return image


def clip() -> Image.Image:       # a clipboard with lines
    image, draw = base("#ea580c")
    draw.rounded_rectangle((250, 200, 774, 860), radius=60, fill=WHITE)
    draw.rounded_rectangle((390, 140, 634, 280), radius=40, fill="#7c2d12")
    for y in (400, 520, 640):
        draw.rounded_rectangle((330, y, 694, y + 56), radius=28, fill="#ea580c")
    return image


def explorer() -> Image.Image:   # a folder and a magnifier
    image, draw = base("#16a34a")
    draw.rounded_rectangle((170, 260, 480, 400), radius=40, fill=WHITE)
    draw.rounded_rectangle((170, 330, 854, 780), radius=50, fill=WHITE)
    cx, cy, r = 600, 560, 140
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline="#16a34a", width=56)
    draw.line((cx + 95, cy + 95, cx + 240, cy + 240), fill="#16a34a", width=80)
    return image


def editor() -> Image.Image:     # code brackets and a cursor
    image, draw = base("#4338ca")
    draw.line([(390, 300), (210, 512), (390, 724)], fill=WHITE, width=84, joint="curve")
    draw.line([(634, 300), (814, 512), (634, 724)], fill=WHITE, width=84, joint="curve")
    draw.line([(560, 270), (464, 754)], fill="#a5b4fc", width=72)
    return image


def check() -> Image.Image:      # a heartbeat line
    image, draw = base("#dc2626")
    points = [(170, 540), (350, 540), (430, 330), (540, 760), (630, 440), (690, 540), (854, 540)]
    draw.line(points, fill=WHITE, width=78, joint="curve")
    for x, y in (points[0], points[-1]):
        draw.ellipse((x - 39, y - 39, x + 39, y + 39), fill=WHITE)
    return image


def setup() -> Image.Image:      # a switch, turned on
    image, draw = base("#475569")
    draw.rounded_rectangle((170, 360, 854, 664), radius=152, fill=WHITE)
    draw.ellipse((570, 390, 814, 634), fill="#22c55e")
    return image


ICONS = {"ai-guide": guide, "ai-chat": chat, "ai-screen": screen, "ai-clip": clip,
         "ai-explorer": explorer, "ai-editor": editor, "ai-check": check, "ai-setup": setup}


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("ai-suite/windows/icons")
    out.mkdir(parents=True, exist_ok=True)
    for name, draw in ICONS.items():
        image = draw().resize((256, 256), Image.LANCZOS)
        image.save(out / f"{name}.ico", sizes=SIZES)
        print(out / f"{name}.ico")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""aitext proof | tr | ask | read | hotkeys | open | guide | explorer | editor"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from ailang import Messages

from .llm import LlmConfig
from .tasks import LANGUAGES, diff_segments, render_diff, run

_ = Messages("aitext")


def _input_text(args) -> str:
    if args.file:
        return Path(args.file).read_text(encoding="utf-8-sig")
    if args.text:
        return " ".join(args.text)
    if sys.stdin.isatty():
        raise RuntimeError("Pass the text as arguments, with --file, or on standard input.")
    return sys.stdin.read()


def _config(args) -> LlmConfig:
    return LlmConfig.from_env(model=args.model, url=args.url, api=args.api)


def cmd_proof(args) -> int:
    text = _input_text(args)
    result = run("proof", text, _config(args))
    if args.diff:
        segments = diff_segments(text, result)
        changes = sum(1 for op, _text in segments if op != "=")
        print(render_diff(segments, color=sys.stdout.isatty() and not args.plain), end="" if result.endswith("\n") else "\n")
        print(_("(Changes: {n})", n=changes) if changes else _("(No changes)"), file=sys.stderr)
    else:
        sys.stdout.write(result if result.endswith("\n") else result + "\n")
    return 0


def cmd_translate(args) -> int:
    text = _input_text(args)
    result = run("translate", text, _config(args), target=args.to)
    sys.stdout.write(result if result.endswith("\n") else result + "\n")
    return 0


def cmd_ask(args) -> int:
    from .assist import ask_files
    answer, sources = ask_files(_config(args), " ".join(args.question))
    print(answer)
    for n, path in sources:
        print(f"  [{n}] {path}")
    return 0


def cmd_read(args) -> int:
    from PIL import Image
    from .assist import png_base64, read_image
    with Image.open(args.image) as image:
        print(read_image(_config(args), png_base64(image), args.mode))
    return 0


def cmd_hotkeys(args) -> int:
    from .daemon import run_daemon
    return run_daemon(_config(args), proof_key=args.proof, translate_key=args.translate, target=args.to,
                      chat_key=args.chat, screen_key=args.screen, clip_key=args.clip,
                      clipboard_history=not args.no_clipboard_history)


def cmd_open(args) -> int:
    from .opener import open_feature
    return open_feature(args.feature)


def cmd_guide(args) -> int:
    from .guide import run_guide
    return run_guide(_config(args))


def cmd_explorer(args) -> int:
    from .explorer import run_explorer
    return run_explorer(_config(args), args.folder)


def cmd_editor(args) -> int:
    from .editor import run_editor
    return run_editor(_config(args), args.file)


def hotkey_default(name: str, default: str) -> str:
    """A hotkey from the user environment variable AISUITE_KEY_<name>, else the default."""
    return os.environ.get(f"AISUITE_KEY_{name}", "").strip() or default


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        prog="aitext", description=_("Proofread, translate, chat and read the screen with a local LLM"))
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--model")
        p.add_argument("--url")
        p.add_argument("--api", choices=["ollama", "openai"])

    def text_input(p):
        p.add_argument("text", nargs="*", help="text to process (default: standard input)")
        p.add_argument("-f", "--file")

    p = sub.add_parser("proof", help="proofread")
    text_input(p)
    common(p)
    p.add_argument("--diff", action="store_true", help="show what changed")
    p.add_argument("--plain", action="store_true", help="diff as [-old-]{+new+} without colours")
    p.set_defaults(func=cmd_proof)

    p = sub.add_parser("tr", help="translate (into the display language; text already in it into English)")
    text_input(p)
    common(p)
    p.add_argument("--to", choices=sorted(LANGUAGES), help="target language")
    p.set_defaults(func=cmd_translate)

    p = sub.add_parser("ask", help="answer a question from your own files (needs the aisearch server)")
    p.add_argument("question", nargs="+")
    common(p)
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("read", help="read the text in an image, translate it, or explain it")
    p.add_argument("image")
    p.add_argument("--mode", choices=["ocr", "translate", "explain"], default="ocr")
    common(p)
    p.set_defaults(func=cmd_read)

    p = sub.add_parser("hotkeys", help="Windows: the hotkey helper (proofread, translate, chat, screen, clipboard)")
    common(p)
    # Each key can also be set with a user environment variable, AISUITE_KEY_<NAME>.
    # The chat is not on Ctrl+Alt+Space, which the Claude and other desktop apps use.
    p.add_argument("--proof", default=hotkey_default("PROOF", "ctrl+alt+p"))
    p.add_argument("--translate", default=hotkey_default("TRANSLATE", "ctrl+alt+t"))
    p.add_argument("--chat", default=hotkey_default("CHAT", "ctrl+alt+c"), help="AI chat (in place of Copilot)")
    p.add_argument("--screen", default=hotkey_default("SCREEN", "ctrl+alt+s"), help="read the text in a part of the screen")
    p.add_argument("--clip", default=hotkey_default("CLIP", "ctrl+alt+v"), help="clipboard history")
    p.add_argument("--no-clipboard-history", action="store_true")
    p.add_argument("--to", choices=sorted(LANGUAGES), help="fixed translation target")
    p.set_defaults(func=cmd_hotkeys)

    # The desktop icons.
    p = sub.add_parser("open", help="Windows: open the chat, screen text or clipboard history in the running helper")
    p.add_argument("feature", choices=["chat", "screen", "clip"])
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("guide", help="the 'What the AI can do' window")
    common(p)
    p.set_defaults(func=cmd_guide)

    p = sub.add_parser("explorer", help="AI Explorer: find files by meaning, summarise them, ask about them")
    p.add_argument("folder", nargs="?", help="the folder to open (default: Documents), or a file to summarise")
    common(p)
    p.set_defaults(func=cmd_explorer)

    p = sub.add_parser("editor", help="AI Editor: scripts and text, with the AI writing, explaining and fixing code")
    p.add_argument("file", nargs="?")
    common(p)
    p.set_defaults(func=cmd_editor)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (RuntimeError, ValueError) as error:   # ValueError: a hotkey that can't be read
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

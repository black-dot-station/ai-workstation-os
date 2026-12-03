"""ailang show | generate [--lang TAG]"""

from __future__ import annotations

import argparse
import sys

from . import candidates, is_english, language_name, system_language
from .translate import generate, has_shipped, ollama_translator, shipped_packages


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ailang", description="Messages of the AI suite in the display language")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show", help="the language the tools use")
    gen = sub.add_parser("generate", help="translate the messages into a language the suite doesn't ship, with the local AI")
    gen.add_argument("--lang", help="language tag (default: the Windows display language)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    tag = getattr(args, "lang", None) or system_language()
    if args.command == "show":
        print(f"{tag} ({language_name(tag)}); catalogs tried: {', '.join(candidates(tag))}")
        print("packages: " + ", ".join(shipped_packages()))
        return 0
    if is_english(tag):
        print(f"{tag}: English, nothing to translate.")
        return 0
    if all(has_shipped(package, tag) for package in shipped_packages()):
        print(f"{tag}: the translation comes with the suite.")
        return 0
    print(f"Translating the messages into {language_name(tag)} ({tag}) with the local AI…")
    try:
        written = generate(tag, ollama_translator())
    except OSError as error:                  # includes urllib's URLError and timeouts
        print(f"The local AI didn't answer: {error}. The messages stay English where they aren't translated yet.")
        return 1
    print("Done: " + ", ".join(p.name for p in written))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

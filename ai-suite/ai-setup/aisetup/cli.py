"""aisetup: talk to a local LLM to turn back on what you need after installing AtlasOS."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ailang import Messages

from . import catalog, llm
from .chat import Session
from .run import Context
from .state import read_state, state_text

_ = Messages("aisetup")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["plan"]:            # before Atlas: decide what to keep (plan.py)
        from .plan import main as plan_main
        return plan_main(argv[1:])
    parser = argparse.ArgumentParser(prog="aisetup", description=__doc__)
    parser.add_argument("--model", help=_("model name (default: the environment variable AISUITE_MODEL)"))
    parser.add_argument("--url", help=_("LLM server (default: Ollama; if it isn't found, Strata at {url} is tried too)",
                                        url=llm.STRATA_URL.removeprefix("http://")))
    parser.add_argument("--api", choices=["ollama", "openai"],
                        help=_("openai: Strata, llama.cpp server, LM Studio and the like"))
    # argparse reads % in help texts: the folder goes in as a value with %% already doubled.
    parser.add_argument("--atlas-dir", type=Path,
                        help=_("AtlasDesktop folder (default: {folder})", folder="%%WINDIR%%\\AtlasDesktop"))
    parser.add_argument("--no-ai", action="store_true", help=_("don't use the LLM; work with /list and /run only"))
    parser.add_argument("--dry-run", action="store_true", help=_("go as far as the confirmation, but change nothing"))
    parser.add_argument("--pause", action="store_true",
                        help=_("wait for Enter at the end (when opened from a shortcut)"))
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    print(_("AtlasOS setup assistant"))
    print(_("Reading this PC's state…"))
    actions = catalog.build(args.atlas_dir)
    if not any(a.kind == "atlas" for a in actions):
        print("  !! " + _("AtlasDesktop wasn't found, so Atlas's toggles can't be used (--atlas-dir gives the folder)."))
    state = read_state()

    config = None
    if not args.no_ai:
        explicit = bool(args.url or args.api)
        config = llm.detect(llm.LlmConfig.from_env(model=args.model, url=args.url, api=args.api), explicit)
        if config is None:
            print("  !! " + _("No LLM server found. Start Ollama and get a model ({command}),\n"
                          "     or give Strata or another server with {options}.\n"
                          "     For now you can use /list and /run.",
                          command="ollama pull " + llm.LlmConfig.model,
                          options="--api openai --url " + llm.STRATA_URL))
        else:
            print("  " + _("AI: {model} ({url})", model=config.model, url=config.url))

    session = Session(actions, state_text(state), Context(),
                      llm=(lambda messages: llm.chat(config, messages)) if config else None,
                      dry_run=args.dry_run, state=state)
    if args.dry_run:
        print("  " + _("Dry run (--dry-run): nothing will change."))
    print()
    print(_("Tell me what you want to do on this PC. Of the features this build turned off, "
            "I'll turn back on only the ones you need."))
    print(_('For example: "use Bluetooth earphones", "see shared folders", "search the documents on drive D"'))
    print(_("Each action runs only after you confirm it. /help shows how to use this; /quit ends.") + "\n")
    try:
        while True:
            try:
                line = input(_("You> "))
            except EOFError:
                break
            if not session.handle(line):
                break
    except KeyboardInterrupt:
        print()
    finally:
        if config is not None:
            llm.unload(config)
    shortcut = Messages("windows")("AI setup")   # the Start menu shortcut, named by windows/setup.ps1
    print(_('Finished. To continue later, open "{shortcut}" from the Start menu.', shortcut=shortcut))
    if args.pause:
        try:
            input(_("Press Enter to close."))
        except (EOFError, KeyboardInterrupt):
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

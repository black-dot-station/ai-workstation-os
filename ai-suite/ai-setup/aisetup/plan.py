"""aisetup plan: before Atlas, decide which of this build's cuts this PC keeps.

Start-Here.cmd runs this after the AI is set up and before Atlas Manager opens. Nothing on
the PC changes here: the result is %ProgramData%\\AtlasAI\\plan.json, which the Atlas package
applies during its install.
"""

from __future__ import annotations

import argparse
import sys

from ailang import Messages

from . import keep, llm
from .before import Consultation

_ = Messages("aisetup")


def main(argv: list[str] | None = None) -> int:
    """0: plan saved; 1: stopped without saving; 2: the AI isn't answering, or an unknown id."""
    parser = argparse.ArgumentParser(prog="aisetup plan", description=__doc__)
    parser.add_argument("--keep", help="comma-separated ids to keep, without asking (see --list); '' keeps nothing")
    parser.add_argument("--list", action="store_true", help="show the ids and exit")
    parser.add_argument("--model", help="model (default: AISUITE_MODEL)")
    parser.add_argument("--url", help="Ollama (default: AISUITE_LLM_URL, else 127.0.0.1:11434)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    if args.list:
        for f in keep.FEATURES:
            print(f"{f.id:<22} {f.text()}")
        return 0

    print(_("Before Atlas: which features this PC keeps"))
    if args.keep is not None:
        ids = [i.strip() for i in args.keep.split(",") if i.strip()]
        unknown = [i for i in ids if i not in keep.BY_ID]
        if unknown:
            print(_("Unknown feature: {ids} (see --list).", ids=", ".join(unknown)))
            return 2
        return _save(ids)

    config = llm.detect(llm.LlmConfig.from_env(model=args.model, url=args.url, api="ollama"), explicit=True)
    if config is None:
        print(_("The AI doesn't answer. Run Start-Here.cmd again: it sets up Ollama and the models."))
        return 2
    talk = Consultation(lambda messages: llm.chat(config, messages), start=keep.read_plan())
    try:
        chosen = talk.run()
    finally:
        llm.unload(config)
    if chosen is None:
        print(_("Not saved. Atlas isn't installed until a plan is saved."))
        return 1
    return _save(chosen)


def _save(ids: list[str]) -> int:
    path = keep.write_plan(ids)
    names = ", ".join(_(keep.BY_ID[i].label) for i in ids) or _("nothing")
    print(_("Saved: {path}", path=path))
    print(_("Kept: {names}", names=names))
    return 0

"""Before Atlas: talk about how the PC is used and decide which of this build's cuts to skip.

Nothing on the PC changes here. The result is the plan (keep.py) that the Atlas package
applies during its install, so the PC is finished when Atlas restarts it.
"""

from __future__ import annotations

import json
import re
from typing import Callable

from ailang import Messages, language_name

from . import keep
from .keep import BY_ID, FEATURES

_ = Messages("aisetup")

SYSTEM = """You help someone set up a Windows PC before AtlasOS is installed on it.
This build of Atlas turns off the Windows features listed below to free memory for local AI
on an NVIDIA GPU; a local AI suite replaces some of them (marked "replaced").
Find out how the person uses this PC and decide which features to KEEP. Keep only what they
need: every kept feature uses memory again. When a replaced feature is enough, say so.

Rules:
- Use only the ids in the list. Ask a short question when you can't tell.
- "keep" is the complete list of ids to keep after this message, not just new ones.
- Set "done" to true only when the person says they have nothing more to add.
- On a new PC the keyboard may not type their language yet, so they may write it in Latin
  letters (e.g. Japanese "nasi" or "nashi" = none: keep nothing).
- Reply in {language}, briefly, in plain words.
- Output JSON only: {{"reply": "...", "keep": ["bluetooth"], "done": false}}

Features this build turns off:
{catalog}
"""

HELP = """3 7            keep (or stop keeping) features 3 and 7 of the list; 0 keeps nothing
/list          what this build turns off, with the numbers
/keep <id>     keep a feature        /drop <id>   turn it off after all
/done          finish and save       /help        this text"""

# "3 7", "3,7", "３、７": numbers only, typed without an input method too.
_SEPARATORS = re.compile(r"[\s,、，]+")


def numbers(line: str) -> list[int] | None:
    """The numbers in a line of numbers only, or None when it has anything else."""
    parts = [p for p in _SEPARATORS.split(line.strip()) if p]
    # isdecimal, not isdigit: "²" is a digit that int() refuses. int("３") is 3.
    if not parts or not all(p.isdecimal() for p in parts):
        return None
    return [int(p) for p in parts]


def parse(raw: str) -> tuple[str, list[str] | None, bool]:
    """(reply, keep ids or None when the reply has none, done). Unknown ids are dropped."""
    try:
        data = json.loads(raw)
    except ValueError:
        start, end = raw.find("{"), raw.rfind("}")
        try:
            data = json.loads(raw[start:end + 1]) if 0 <= start < end else None
        except ValueError:
            data = None
    if not isinstance(data, dict):      # plain words instead of the JSON: show them as the reply
        return raw.strip(), None, False
    reply = str(data.get("reply") or "").strip()
    ids = data.get("keep")
    chosen = [i for i in ids if isinstance(i, str) and i in BY_ID] if isinstance(ids, list) else None
    return reply, chosen, bool(data.get("done"))


class Consultation:
    def __init__(self, llm: Callable[[list[dict]], str], start: list[str] | None = None,
                 ask: Callable[[str], str] = input, out: Callable[[str], None] = print) -> None:
        self.llm, self.ask, self.out = llm, ask, out
        self.keep: list[str] = [i for i in (start or []) if i in BY_ID]
        self.system = SYSTEM.format(language=language_name(), catalog=keep.catalog_text())
        self.history: list[dict] = []

    def show_keep(self) -> None:
        if self.keep:
            self.out(_("Keeping: {names}", names=", ".join(_(BY_ID[i].label) for i in self.keep)))
        else:
            self.out(_("Keeping: nothing yet (everything in the list will be turned off)"))

    def show_list(self) -> None:
        for n, f in enumerate(FEATURES, 1):
            mark = "*" if f.id in self.keep else " "
            self.out(f"{n:>3} {mark} {f.text()}")

    def _choose(self, chosen: list[int]) -> bool:
        """Numbers from the list: each one is kept, or no longer kept. 0 alone keeps nothing.
        True to go on to saving."""
        if chosen == [0]:
            self.keep = []
            return True
        if not all(1 <= n <= len(FEATURES) for n in chosen):
            self.out(_("Enter numbers from 1 to {last} (0 keeps nothing).", last=len(FEATURES)))
            return False
        for n in dict.fromkeys(chosen):
            fid = FEATURES[n - 1].id
            if fid in self.keep:
                self.keep.remove(fid)
            else:
                self.keep.append(fid)
        return True

    def _converse(self, line: str) -> bool:
        state = "Currently kept: " + (", ".join(self.keep) or "nothing")
        self.history.append({"role": "user", "content": f"{line}\n\n[{state}]"})
        self.out(_("(thinking…)"))
        try:
            raw = self.llm([{"role": "system", "content": self.system}] + self.history[-16:])
        except RuntimeError as error:
            self.out(_("Couldn't ask the AI: {error}", error=error))
            return False
        self.history.append({"role": "assistant", "content": raw})
        reply, chosen, done = parse(raw)
        if reply:
            self.out(f"\nAI: {reply}\n")
        if chosen is not None and chosen != self.keep:
            self.keep = chosen
            self.show_keep()
        return done

    def _command(self, line: str) -> bool:
        name, _sep, rest = line.partition(" ")
        name, rest = name.lower(), rest.strip()
        if name in ("/keep", "/drop") and rest.isdecimal() and 1 <= int(rest) <= len(FEATURES):
            rest = FEATURES[int(rest) - 1].id
        if name == "/help":
            self.out(_(HELP))
        elif name == "/list":
            self.show_list()
        elif name in ("/keep", "/drop"):
            if rest not in BY_ID:
                self.out(_("No feature called {id} (see /list).", id=rest))
            elif name == "/keep" and rest not in self.keep:
                self.keep.append(rest)
            elif name == "/drop" and rest in self.keep:
                self.keep.remove(rest)
            self.show_keep()
        elif name == "/done":
            return True
        else:
            self.out(_("Unknown command. /help shows the commands."))
        return False

    def run(self) -> list[str] | None:
        """The feature ids to keep, or None when the person stopped without saving."""
        self.out(_("This build turns off these Windows features:"))
        self.show_list()
        self.out("")
        self.out(_("Enter the numbers of the features to keep (e.g. 3 7). To keep nothing, enter 0."))
        self.out(_("Or tell me in your own words what you use this PC for, and I'll choose."))
        self.show_keep()
        while True:
            try:
                line = self.ask(_("You> ")).strip()
            except (EOFError, KeyboardInterrupt):
                return None
            if not line:
                continue
            chosen = numbers(line)
            if chosen is not None:
                done = self._choose(chosen)
            elif line.startswith("/"):
                done = self._command(line)
            else:
                done = self._converse(line)
            if done and self.confirm():
                return self.keep

    def confirm(self) -> bool:
        self.out("")
        self.out(_("These stay as Windows has them:"))
        for i in self.keep:
            self.out(f"  + {BY_ID[i].text()}")
        if not self.keep:
            self.out(_("  (nothing)"))
        self.out(_("Everything else in /list is turned off by Atlas."))
        try:
            answer = self.ask(_("Save this and go on to Atlas? [Y/n] ")).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        return answer in ("", "y", "yes", _("y"))

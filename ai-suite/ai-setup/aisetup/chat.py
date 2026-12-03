"""The conversation: the AI proposes ids from the catalog, you confirm each one."""

from __future__ import annotations

from typing import Callable

from ailang import Messages, language_name

from . import catalog
from .catalog import Action
from .llm import parse_reply
from .run import Context, execute, make_plan

_ = Messages("aisetup")

SYSTEM = """You are an assistant that sets up Windows right after AtlasOS has been installed.
To free memory for running local AI on an NVIDIA GPU, this PC has many features turned off.
In their place it has meaning search (aisearch), diagnosis (aidiag), proofreading and translation (aitext)
and notifications (ainotify).

Ask how the person uses the PC and choose the actions they need from "What you can do" below.

Rules:
- You can choose only ids from the list. Anything not in the list can't be run. Don't write commands; explain briefly how to do it by hand.
- When turning a feature back on would make something work, say in a few words what it adds (background services, memory, a restart). Turn back on only what is needed.
- Choose at most 3 actions at a time. If information is missing (such as where a folder is), leave actions empty and ask.
- The person confirms the chosen actions one by one before they run. The results arrive in the next message as "__RESULTS__".
- Reply in __LANGUAGE__, briefly.
- Output JSON only: {"reply": "your reply to the person", "actions": [{"id": "a12", "args": []}]}
  args only for actions that need arguments (folder paths for search-roots, a model name for llm-model).

## This PC's current state
__STATE__

## What you can do (id=action)
__CATALOG__
"""

HELP = """How to use:
  just talk             e.g. "I want to use Bluetooth earphones", "I want to print"
  /list [word]          find an action (e.g. /list print)
  /run <id> [args...]   run an action without the AI (asks first)
  /state                this PC's current state
  /help                 this text
  /quit                 quit (takes the AI model off the GPU)"""

MAX_HISTORY = 16


class Session:
    def __init__(self, actions: list[Action], state_text: str, ctx: Context,
                 llm: Callable[[list[dict]], str] | None,
                 ask: Callable[[str], str] = input, out: Callable[[str], None] = print,
                 dry_run: bool = False, state: dict | None = None) -> None:
        self.actions = actions
        self.index = catalog.by_id(actions)
        self.state_text = state_text
        self.ctx = ctx
        self.llm = llm
        self.ask = ask
        self.out = out
        self.dry_run = dry_run
        self.results = _("[Results]")    # starts the message that gives the model what ran
        self.system = (SYSTEM.replace("__LANGUAGE__", language_name()).replace("__RESULTS__", self.results)
                       .replace("__STATE__", state_text).replace("__CATALOG__", catalog.catalog_text(actions, state)))
        self.history: list[dict] = []

    # -- one line of input --------------------------------------------------
    def handle(self, line: str) -> bool:
        """Returns False when the user wants to stop."""
        line = line.strip()
        if not line:
            return True
        if line.lower() in {"/quit", "/exit", "quit", "exit", "q", _("quit"), _("exit")}:
            return False
        if line.startswith("/"):
            self._command(line)
            return True
        if self.llm is None:
            self.out(_("Not connected to the AI. You can use /list and /run (/help)."))
            return True
        self._converse(line)
        return True

    def _command(self, line: str) -> None:
        name, _sep, rest = line.partition(" ")
        name = name.lower()
        if name == "/help":
            self.out(_(HELP))
        elif name == "/state":
            self.out(self.state_text)
        elif name == "/list":
            found = catalog.search(self.actions, rest.strip()) if rest.strip() else self.actions
            for a in found:
                extra = "  " + _("(!) {warning}", warning=a.warning) if a.warning else ""
                self.out(f"  {a.id:<14} {a.group} / {a.label}{extra}")
            if not found:
                self.out(_("Nothing found."))
        elif name == "/run":
            parts = rest.split()
            if not parts:
                self.out(_("Usage: /run <id> [arguments...]"))
                return
            self.run_action(parts[0], parts[1:])
        else:
            self.out(_("Unknown command. See /help"))

    # -- talking to the model -------------------------------------------------
    def _ask_model(self) -> tuple[str, list[dict]]:
        messages = [{"role": "system", "content": self.system}] + self.history[-MAX_HISTORY:]
        try:
            raw = self.llm(messages)
        except RuntimeError as error:
            self.out(_("Couldn't ask the AI: {error}", error=error))
            return "", []
        reply, proposed = parse_reply(raw)
        self.history.append({"role": "assistant", "content": raw})
        return reply, proposed

    def _converse(self, line: str) -> None:
        self.history.append({"role": "user", "content": line})
        for _round in range(2):   # a second round only to read a diagnosis
            self.out(_("(thinking…)"))
            reply, proposed = self._ask_model()
            if reply:
                self.out(f"\nAI: {reply}\n")
            results, readonly = [], False
            for item in proposed[:3]:
                action = self.index.get(item["id"].lower())
                readonly |= bool(action and action.readonly)
                results.append(f"{item['id']}: {self.run_action(item['id'], item['args'])}")
            if not results:
                return
            self.history.append({"role": "user", "content": self.results + "\n" + "\n".join(results)})
            if not readonly:
                return

    # -- running ------------------------------------------------------------
    def run_action(self, action_id: str, args: list[str]) -> str:
        action = self.index.get(action_id.lower())
        if action is None:
            self.out(_("There is no action called {id} (/list finds them)", id=action_id))
            return _("Not run: it isn't an action in the list")
        try:
            plan = make_plan(action, args, self.ctx)
        except ValueError as error:
            self.out(_("{id} can't run: {error}", id=action.id, error=error))
            return _("Not run: the arguments aren't right ({error})", error=error)
        if not action.readonly:
            self.out("\n" + _("Action to run [{id}]: {summary}", id=action.id, summary=plan.summary))
            if action.admin:
                self.out("  " + _("Admin rights: {admin}", admin=action.admin))
            if action.warning:
                self.out("  " + _("Warning: {warning}", warning=action.warning))
            if not self.confirm("  " + _("Run it? [y/N] ")):
                self.out("  " + _("Cancelled."))
                return _("The user cancelled it")
        else:
            self.out(_("({summary}…)", summary=plan.summary))
        ok, detail = execute(plan, dry_run=self.dry_run)
        if action.readonly:
            self.out(detail)
            return detail
        self.out("  " + (_("Done: {detail}", detail=detail) if ok else _("Failed: {detail}", detail=detail)))
        if ok and plan.after:
            self.out(f"  {plan.after}")
        result = _("Succeeded ({detail})", detail=detail) if ok else _("Failed ({detail})", detail=detail)
        return result + (f" {plan.after}" if ok and plan.after else "")

    def confirm(self, prompt: str) -> bool:
        try:
            return self.ask(prompt).strip().lower() in {"y", "yes", _("y")}
        except EOFError:
            return False

"""aidiag collect | check | ask"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import _
from .collect import collect
from .llm import LlmConfig, ask, build_prompt
from .rules import analyse, start_name

MARK = {"error": "✖", "warning": "!", "info": "·"}


def _snapshot(args) -> dict:
    if args.snapshot:
        data = json.loads(Path(args.snapshot).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or not isinstance(data.get("services"), list):
            raise RuntimeError(_("{path} isn't an aidiag snapshot (make one with 'aidiag collect -o').",
                                 path=args.snapshot))
        return data
    print(_("Collecting the last {hours} hours of logs and the service state…", hours=args.hours), file=sys.stderr)
    return collect(args.hours)


def _print_analysis(analysis, verbose: bool) -> None:
    if not analysis.findings:
        print(_("The rules found no problems."))
    for f in analysis.findings:
        if f.severity == "info" and not verbose:
            continue
        print(f"{MARK[f.severity]} {f.title}" + ("  " + _("(last: {time})", time=f.last_seen[:19]) if f.last_seen else ""))
        if f.detail:
            print(f"    {f.detail}")
        for fix in f.fixes:
            print("    " + _("To revert: {command}", command=fix))
    hidden = sum(1 for f in analysis.findings if f.severity == "info")
    if hidden and not verbose:
        print(_("(Notes hidden: {count}. Show them with -v.)", count=hidden))
    if verbose:
        print("\n" + _("Services changed from the Windows defaults: {count}", count=len(analysis.changed)))
        for c in analysis.changed:
            default = start_name(c["default"]) or _("unknown")
            print(f"  {c['name']}: {start_name(c['start']) or c['start']} ← {default}"
                  + (f"  {c['effect']}" if c["effect"] else ""))
        if analysis.top_errors:
            print("\n" + _("Other repeated errors:"))
            for e in analysis.top_errors:
                print(f"  {e['provider']} ID {e['id']} ×{e['count']}: {e['message'][:120]}")


def cmd_collect(args) -> int:
    snapshot = collect(args.hours)
    text = json.dumps(snapshot, ensure_ascii=False, indent=1)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(_("Wrote {path}: {services} services, {events} events",
                path=args.output, services=len(snapshot["services"]), events=len(snapshot["events"])))
    else:
        print(text)
    return 0


def cmd_check(args) -> int:
    analysis = analyse(_snapshot(args))
    _print_analysis(analysis, args.verbose)
    errors = [f for f in analysis.findings if f.severity == "error"]
    if errors and args.notify:
        from .notify import notify
        body = "\n".join(f.title for f in errors[:3])
        if len(errors) > 3:
            body += "\n" + _("and {count} more", count=len(errors) - 3)
        body += "\n" + _("For details, run {command}", command="aidiag check")
        notify(_("Diagnosis found problems: {count}", count=len(errors)), body, level="error",
               source="aidiag", timeout=60)   # stays in the history; on top for good it hid other apps' buttons
    return 1 if errors else 0


def cmd_ask(args) -> int:
    snapshot = _snapshot(args)
    analysis = analyse(snapshot)
    prompt = build_prompt(" ".join(args.symptom), analysis, snapshot)
    if args.show_prompt:
        print(prompt)
        return 0
    _print_analysis(analysis, verbose=False)
    config = LlmConfig(
        # Tool-specific variables first, then the suite-wide ones setup.ps1 writes.
        url=args.url or os.environ.get("AIDIAG_LLM_URL") or os.environ.get("AISUITE_LLM_URL") or LlmConfig.url,
        model=args.model or os.environ.get("AIDIAG_MODEL") or os.environ.get("AISUITE_MODEL") or LlmConfig.model,
        api=args.api or os.environ.get("AIDIAG_API") or os.environ.get("AISUITE_API") or LlmConfig.api,
    )
    print("\n--- " + _("Diagnosis by {model}", model=config.model) + " ---", file=sys.stderr)
    try:
        print(ask(config, prompt))
    except RuntimeError as error:
        print(_("error: {error}", error=error), file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # non-ASCII output on a legacy code page console (cp932, …)
    parser = argparse.ArgumentParser(
        prog="aidiag", description=_("Diagnose problems on a stripped-down Windows with rules and a local LLM"))
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--hours", type=int, default=24, help=_("how far back to read the event logs"))
        p.add_argument("--snapshot", help=_("analyse a saved snapshot instead of this PC"))

    p = sub.add_parser("collect", help=_("save this PC's state as JSON"))
    p.add_argument("--hours", type=int, default=24)
    p.add_argument("-o", "--output")
    p.set_defaults(func=cmd_collect)

    p = sub.add_parser("check", help=_("rule-based checks only (no LLM)"))
    common(p)
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--notify", action="store_true", help=_("show errors through ainotify (for scheduled runs)"))
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("ask", help=_("rules plus a local LLM's diagnosis of a symptom"))
    common(p)
    p.add_argument("symptom", nargs="*", help=_("what went wrong, in your words"))
    p.add_argument("--model")
    p.add_argument("--url")
    p.add_argument("--api", choices=["ollama", "openai"])
    p.add_argument("--show-prompt", action="store_true", help=_("print the prompt instead of asking"))
    p.set_defaults(func=cmd_ask)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except RuntimeError as error:
        print(_("error: {error}", error=error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

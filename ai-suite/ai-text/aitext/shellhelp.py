"""'ai' in Command Prompt or PowerShell (C:\\aisuite\\bin\\ai.cmd).

    ai <what you want to do>      the AI writes the command, says what it does, and runs it if you say y
    <command> | ai [question]     the AI explains what the command printed (an error, a long listing...)
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys

from ailang import Messages

from .coding import COMMAND_PROMPT, OUTPUT_PROMPT, SHELLS, prompt, risks, split_answer
from .llm import LlmConfig, chat_messages

_ = Messages("aitext")

MAX_INPUT = 8000          # characters of piped or printed output sent to the AI
SHELL_NAMES = {"powershell.exe": "powershell", "pwsh.exe": "powershell"}
WRAPPERS = {"python.exe", "pythonw.exe", "py.exe", "cmd.exe"}   # this command's own launchers


def calling_shell(table: dict[int, tuple[int, str]] | None = None, pid: int | None = None) -> str:
    """'powershell' or 'cmd': the shell the user typed 'ai' in.

    ai.cmd runs in a cmd.exe of its own, so look past python.exe and cmd.exe for a PowerShell."""
    if table is None:
        if sys.platform != "win32":
            return "powershell" if os.environ.get("PSModulePath") else "cmd"
        from . import win
        table = win.process_table()
    pid = os.getpid() if pid is None else pid
    seen = set()
    while pid in table and pid not in seen:
        seen.add(pid)
        pid = table[pid][0]
        name = table.get(pid, (0, ""))[1].lower()
        if name in SHELL_NAMES:
            return SHELL_NAMES[name]
        if name not in WRAPPERS:
            break
    return "cmd"


def shell_command(shell: str, command: str) -> list[str] | str:
    if shell == "powershell":   # encoded: no quoting problems, whatever the command holds
        script = "$ProgressPreference = 'SilentlyContinue'\n" + command   # no progress bars in the output
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        # NonInteractive: a command that asks for input stops with an error instead of waiting unseen.
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-OutputFormat", "Text", "-EncodedCommand", encoded]
    return f'cmd.exe /d /s /c "{command}"'   # /s: cmd takes everything inside the outer quotes as is


def decode(data: bytes) -> str:
    for encoding in ("utf-8", "oem" if sys.platform == "win32" else "latin-1"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def ask(config: LlmConfig, text: str) -> str:
    return chat_messages(config, [{"role": "user", "content": text}])


def explain_output(config: LlmConfig, output: str, about: str = "") -> int:
    print(_("Asking the AI… ({model})", model=config.model), file=sys.stderr, flush=True)
    about_text = f" ({about})" if about else ""
    print(ask(config, prompt(OUTPUT_PROMPT, output=output[-MAX_INPUT:], about=about_text)))
    return 0


def run(shell: str, command: str) -> tuple[int, str]:
    """Run it here, show what it prints, and keep that for the AI."""
    process = subprocess.Popen(shell_command(shell, command), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    kept = []
    for raw in iter(process.stdout.readline, b""):
        line = decode(raw)
        kept.append(line)
        sys.stdout.write(line.replace("\r\n", "\n"))
        sys.stdout.flush()
    return process.wait(), "".join(kept)


def usage() -> None:
    print(_("ai: the local AI writes the command for you."))
    print()
    print("  " + _("ai show the 5 biggest files in this folder"))
    print("  " + _("ai how much space is left on each drive"))
    print("  " + _("ipconfig | ai what is my IP address"))
    print()
    print(_("It shows the command and what it does, and runs it only if you answer y. "
            "Commands that change folders or settings for this window (cd, set) don't carry over."))


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure") and not sys.stdout.isatty():
        sys.stdout.reconfigure(errors="replace")   # written to a file: never fail on a character
    request = " ".join(sys.argv[1:] if argv is None else argv).strip()
    config = LlmConfig.from_env()
    try:
        if not sys.stdin.isatty():   # something was piped in: explain it
            piped = decode(sys.stdin.buffer.read()[-MAX_INPUT * 4:]).strip()
            if piped:
                return explain_output(config, piped, request)
        if not request:
            usage()
            return 0
        shell = calling_shell()
        print(_("Asking the AI… ({model})", model=config.model), file=sys.stderr, flush=True)
        answer = ask(config, prompt(COMMAND_PROMPT, shell=SHELLS[shell], request=request))
        command, notes = split_answer(answer)
        if not command or not command.strip():
            print(answer)
            return 1
        command = command.strip()
        print()
        for line in command.splitlines():
            print(f"    {line}")
        print()
        if notes:
            print(notes)
        found = risks(command)
        if found:
            print(_("Careful: this command {what}.", what=_(", ").join(found)))
        try:
            reply = input(_("Run it? [y/N] ")).strip().lower()
        except EOFError:
            reply = ""
        if not reply.startswith("y") and reply != _("y").lower():
            print(_("Not run. You can copy the command above."))
            return 0
        code, output = run(shell, command)
        if code != 0 and output.strip():
            try:
                again = input(_("It ended with an error ({code}). Ask the AI why? [y/N] ", code=code)).strip().lower()
            except EOFError:
                again = ""
            if again.startswith("y") or again == _("y").lower():
                return explain_output(config, output, _("the command was: {command}", command=command))
        return code
    except (RuntimeError, OSError) as error:   # the AI isn't running, and the like
        print(_("Error: {error}", error=error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())

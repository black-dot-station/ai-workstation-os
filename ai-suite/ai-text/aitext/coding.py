"""What the AI Editor and the 'ai' terminal command share: the kinds of script, the prompts,
reading code out of an answer, spotting risky code, and how a script is run."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

from ailang import Messages, language_name

_ = Messages("aitext")


@dataclass(frozen=True)
class Kind:
    key: str
    label: str            # shown in the editor
    prompt: str           # what the model is told it is writing
    ext: str              # for a new file
    exts: tuple[str, ...]
    runnable: bool


KINDS = {
    "powershell": Kind("powershell", "PowerShell", "a Windows PowerShell 5.1 script", ".ps1",
                       (".ps1", ".psm1", ".psd1"), True),
    "cmd": Kind("cmd", _("Command Prompt (batch)"), "a Windows batch file for cmd.exe", ".cmd", (".cmd", ".bat"), True),
    "python": Kind("python", "Python", "a Python 3 script", ".py", (".py", ".pyw"), True),
    "text": Kind("text", _("Text"), "plain text", ".txt", (), False),
}


def kind_for(path: Path | None) -> str:
    suffix = path.suffix.lower() if path else ""
    return next((k.key for k in KINDS.values() if suffix in k.exts), "text" if path else "powershell")


# What the model gets wrong without being told, per Kind.prompt or shell (see prompt()). The
# Downloads folder above all: the model reaches for [Environment]::GetFolderPath('MyDownloads'),
# which doesn't exist, and "fixes" it with other names that don't either, or with Documents.
HINTS = {
    "a Windows PowerShell 5.1 script": (
        "It runs in Windows PowerShell 5.1: use only commands, parameters and .NET members that exist there. "
        "The user's Downloads folder is (Join-Path $env:USERPROFILE 'Downloads'): "
        "[Environment]::GetFolderPath has no value for Downloads.\n"),
    "Windows PowerShell 5.1": (
        "Use only commands and parameters that exist in Windows PowerShell 5.1. "
        "The user's Downloads folder is (Join-Path $env:USERPROFILE 'Downloads').\n"),
    "a Windows batch file for cmd.exe": "The user's Downloads folder is \"%USERPROFILE%\\Downloads\".\n",
    "cmd.exe (Command Prompt)": "The user's Downloads folder is \"%USERPROFILE%\\Downloads\".\n",
    "a Python 3 script": "The user's Downloads folder is Path.home() / \"Downloads\".\n",
}

# The prompts. {language} is the display language, {kind} what Kind.prompt says, {hint} its HINTS.
WRITE_PROMPT = ("Write {kind} for Windows that does this: {request}\n{hint}"
                "Reply with the complete code in one code block, then one or two short sentences in {language} "
                "saying how to use it. Write the comments in the code in {language}. "
                "Don't delete or change anything the request doesn't ask for.")
TEXT_PROMPT = ("Write this in {language}: {request}\n"
               "Reply with the text in one code block, then nothing else.")
EDIT_PROMPT = ("Here is {kind}:\n```\n{code}\n```\n"
               "Change it like this: {request}\n{hint}"
               "Reply with the whole changed code (only the part shown above) in one code block, then one or two "
               "short sentences in {language} saying what you changed.")
FIX_PROMPT = ("Find and fix the mistakes in this {kind}.\n```\n{code}\n```\n{ran}{hint}"
              "Keep what the code is for: don't make an error go away by using another folder, file or command "
              "that does something else.\n"
              "Reply with the whole corrected code in one code block, then a short list in {language} of what "
              "you fixed. If nothing needs fixing, return the code unchanged and say so.")
RAN = "When it ran, it printed this (exit code {code}):\n```\n{output}\n```\n"
EXPLAIN_PROMPT = ("Explain in {language}, briefly and step by step, what this {kind} does, for someone who has "
                  "never written code. Say clearly if it deletes files, changes settings, downloads things or "
                  "needs administrator rights.\n```\n{code}\n```")
COMMAND_PROMPT = ("Turn the request into one {shell} command for Windows: {request}\n{hint}"
                  "Reply with the command in one code block, then one short sentence in {language} saying what it "
                  "does. If the request can be met by only reading or listing, don't change anything. "
                  "If the command deletes or changes things, say so.")
OUTPUT_PROMPT = ("Here is what a command printed on Windows{about}.\n```\n{output}\n```\n"
                 "Explain in {language}, briefly, what it means. If it is an error, say the likely cause and "
                 "what to do next, with a command if one helps.")
SHELLS = {"powershell": "Windows PowerShell 5.1", "cmd": "cmd.exe (Command Prompt)"}

MAX_CODE = 8000   # characters of code sent at once (the model's context is 8192 tokens)

FENCE = re.compile(r"```[^\n`]*\n(.*?)```", re.S)


def split_answer(answer: str) -> tuple[str | None, str]:
    """(the code in the first code block, the rest of the answer). No block: (None, answer)."""
    found = FENCE.search(answer)
    if not found:
        return None, answer.strip()
    rest = (answer[:found.start()] + answer[found.end():]).strip()
    return found.group(1).rstrip("\n"), rest


def fit(code: str, like: str) -> str:
    """The new code ends with a line break when the code it replaces did."""
    return code + "\n" if like.endswith("\n") and not code.endswith("\n") else code


def prompt(template: str, **values) -> str:
    hint = HINTS.get(values.get("kind") or values.get("shell") or "", "")
    return template.format(language=language_name(), hint=hint, **values)


def risks(code: str) -> list[str]:
    """What the code may do that is hard to undo, in the user's language (empty: nothing found)."""
    found = [
        (r"\b(Remove-Item|rm|ri|del|erase|rd|rmdir)\b(?!-)", _("deletes files")),
        (r"\b(Format-Volume|Clear-Disk|Initialize-Disk|diskpart)\b|\bformat\s+[a-z]:", _("formats or erases a disk")),
        (r"\breg(\.exe)?\s+(add|delete|import)\b|\b(Set|New|Remove)-ItemProperty\b|\bHKLM:|\bHKCU:",
         _("changes the registry")),
        (r"\bbcdedit\b|\b(Stop|Restart)-Computer\b|\bshutdown(\.exe)?\s", _("changes how Windows starts, or turns it off")),
        (r"\b(Set|Stop|Remove)-Service\b|\bsc(\.exe)?\s+(config|delete|stop)\b", _("changes services")),
        (r"\b(Invoke-WebRequest|Invoke-RestMethod|iwr|irm|curl|wget|bitsadmin)\b|DownloadFile|DownloadString",
         _("downloads from the internet")),
        (r"\b(Invoke-Expression|iex)\b", _("runs code it builds while running")),
    ]
    return [what for pattern, what in found if re.search(pattern, code, re.I)]


def python_exe() -> str:
    """python.exe next to this Python (pythonw.exe has no console output)."""
    here = Path(sys.executable)
    console = here.with_name("python.exe")
    return str(console if console.exists() else here)


def run_command(path: Path, kind: str) -> list[str] | None:
    if kind == "powershell":
        # NonInteractive: Read-Host would wait on a console nobody sees; it stops with an error instead.
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(path)]
    if kind == "cmd":
        return ["cmd.exe", "/d", "/c", str(path)]
    if kind == "python":
        return [python_exe(), "-u", str(path)]
    return None


def output_encoding(kind: str) -> str:
    """Console programs write in the OEM code page; Python is told to write UTF-8."""
    if kind == "python" or sys.platform != "win32":
        return "utf-8"
    return "oem"

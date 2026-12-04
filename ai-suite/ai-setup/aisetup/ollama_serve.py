"""Run the Ollama server without a window: the \\aisuite\\ollama task at sign-in.

Ollama's own app opens a chat window, starts at every sign-in and downloads updates in the
background, so setup takes it out of the startup folder and this runs the server instead:
    pythonw.exe windows\\launch.pyw ollama aisetup.ollama_serve
The server's output goes to the launcher's log (%LOCALAPPDATA%\\aisuite\\logs\\ollama.log).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from ailang import Messages

_ = Messages("aisetup")

URL = "http://127.0.0.1:11434"
CREATE_NO_WINDOW = 0x08000000


def find_ollama() -> str | None:
    """ollama.exe where the installer puts it, else on PATH."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidate = Path(local) / "Programs" / "Ollama" / "ollama.exe"
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ollama")


def answers(url: str = URL, timeout: float = 3) -> bool:
    """Whether an Ollama server already answers at url."""
    try:
        with urllib.request.urlopen(f"{url}/api/version", timeout=timeout):
            return True
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    del argv
    if answers():
        print(_("Ollama already answers at {url}; nothing to start.", url=URL))
        return 0
    exe = find_ollama()
    if not exe:
        print(_("ollama.exe was not found. Run the AI setup again."))
        return 1
    print(_("Starting the Ollama server: {exe} serve", exe=exe), flush=True)
    flags = CREATE_NO_WINDOW if sys.platform == "win32" else 0
    return subprocess.call([exe, "serve"], stdout=sys.stdout, stderr=subprocess.STDOUT, creationflags=flags)


if __name__ == "__main__":
    raise SystemExit(main())

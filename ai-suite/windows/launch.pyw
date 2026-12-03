"""Run one of the suite's tools without a console window, logging to a file.

Usage (from a scheduled task):
    .venv\\Scripts\\pythonw.exe windows\\launch.pyw <name> <module> [args...]
e.g.
    pythonw.exe windows\\launch.pyw notify ainotify.cli run

Output goes to %LOCALAPPDATA%\\aisuite\\logs\\<name>.log (the last 2 MB are kept).
"""

import os
import runpy
import sys
import traceback
from datetime import datetime
from pathlib import Path


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit("usage: launch.pyw <name> <module> [args...]")
    name, module, args = sys.argv[1], sys.argv[2], sys.argv[3:]
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "aisuite" / "logs"
    base.mkdir(parents=True, exist_ok=True)
    log_path = base / f"{name}.log"
    if log_path.exists() and log_path.stat().st_size > 2 * 1024 * 1024:
        data = log_path.read_bytes()[-1024 * 1024:]
        log_path.write_bytes(data)
    log = open(log_path, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log
    print(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S} start {module} {' '.join(args)} (pid {os.getpid()})")
    sys.argv = [module, *args]
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as exit_:
        print(f"=== exit {exit_.code}")
        raise
    except BaseException:
        traceback.print_exc()
        raise


if __name__ == "__main__":
    main()

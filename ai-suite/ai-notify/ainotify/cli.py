"""ainotify run | send | wrap | history"""

from __future__ import annotations

import argparse
import json
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import asdict
from datetime import datetime

from ailang import Messages

from .core import DEFAULT_PORT, LEVELS, History, Notification, app_dir, make_server

_ = Messages("ainotify")


def post(note: Notification, port: int = DEFAULT_PORT, timeout: float = 3.0) -> bool:
    """Send a notification to the running daemon. False when it isn't running."""
    data = json.dumps(asdict(note), ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(f"http://127.0.0.1:{port}/notify", data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout):
            return True
    except (urllib.error.URLError, ConnectionError, TimeoutError):
        return False


def cmd_run(args) -> int:
    try:
        import tkinter as tk
    except ImportError:
        raise RuntimeError(_("tkinter is missing. Use the python.org build of Python."))
    from . import gpuwatch
    from .ui import Toasts

    pending: queue.Queue = queue.Queue()
    history = History(app_dir() / "history.jsonl")
    server = make_server(args.port, history, pending.put)
    stop = threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def gpu_note(note: Notification) -> None:
        history.add(note)
        pending.put(note)

    if not args.no_gpu_watch:
        watcher = gpuwatch.GpuWatcher(drop_mib=args.gpu_drop_mib, min_runtime=args.gpu_min_runtime)
        threading.Thread(target=gpuwatch.watch, args=(gpu_note, stop), kwargs={"watcher": watcher},
                         daemon=True).start()

    root = tk.Tk()
    root.title("ainotify")   # not Tk's default "tk", in the taskbar and screen readers
    root.withdraw()
    toasts = Toasts(root)

    def pump() -> None:
        while not pending.empty():
            toasts.show(pending.get())
        toasts.tick()
        root.after(100, pump)

    import signal
    signal.signal(signal.SIGINT, lambda *_args: root.after(0, root.quit))
    print(_("ainotify: waiting at {url}. Ctrl+C quits.", url=f"http://127.0.0.1:{args.port}/notify"))
    pending.put(Notification(_("Notifications started"), _("Notifications from the local AI tools show up here."),
                             source="ainotify", timeout=4))
    root.after(100, pump)
    try:
        root.mainloop()
    finally:
        stop.set()
        server.shutdown()
    return 0


def cmd_send(args) -> int:
    note = Notification(title=args.title, body=" ".join(args.body), level=args.level,
                        source=args.source, open=args.open, timeout=args.timeout)
    if post(note, args.port):
        return 0
    History(app_dir() / "history.jsonl").add(note)  # keep it for 'history' even when not shown
    print(_("ainotify isn't running; the notification was only saved to the history."), file=sys.stderr)
    return 1


def cmd_wrap(args) -> int:
    """Run a command and notify when it ends, with its exit code and run time."""
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        raise RuntimeError(_("Give the command after --, e.g. ainotify wrap -- python train.py"))
    started = time.monotonic()
    code = subprocess.call(command)
    seconds = time.monotonic() - started
    name = args.name or " ".join(command)[:80]
    minutes, secs = divmod(int(seconds), 60)
    if minutes >= 60:
        length = _("{hours} h {minutes} min", hours=minutes // 60, minutes=minutes % 60)
    else:
        length = _("{minutes} min {seconds} s", minutes=minutes, seconds=secs)
    ok = code == 0
    post(Notification(
        title=_("Done: {name}", name=name) if ok else _("Failed: {name}", name=name),
        body=_("Exit code {code}, {length}", code=code, length=length),
        level="success" if ok else "error", source="wrap", timeout=0 if not ok else 15,
    ), args.port)
    return code


def cmd_history(args) -> int:
    for item in reversed(History(app_dir() / "history.jsonl").recent(args.limit)):
        when = datetime.fromtimestamp(item["time"]).strftime("%m/%d %H:%M")
        source = f" [{item['source']}]" if item.get("source") else ""
        print(f"{when} {item['level']:<7}{source} {item['title']}" + (f" — {item['body']}" if item.get("body") else ""))
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="ainotify", description=_("Notifications for the local AI tools"))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    sub = parser.add_subparsers(dest="command_name", required=True)

    p = sub.add_parser("run", help=_("show notifications (resident)"))
    p.add_argument("--no-gpu-watch", action="store_true", help=_("don't announce finished GPU jobs"))
    p.add_argument("--gpu-drop-mib", type=int, default=2048)
    p.add_argument("--gpu-min-runtime", type=float, default=60.0)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("send", help=_("send a notification"))
    p.add_argument("title")
    p.add_argument("body", nargs="*")
    p.add_argument("--level", choices=LEVELS, default="info")
    p.add_argument("--source", default="")
    p.add_argument("--open", help=_("file, folder or URL to open on click"))
    p.add_argument("--timeout", type=float, default=8.0, help=_("seconds on screen; 0 keeps it"))
    p.set_defaults(func=cmd_send)

    p = sub.add_parser("wrap", help=_("run a command and notify when it ends"))
    p.add_argument("--name", help=_("what to call it in the notification"))
    p.add_argument("command", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_wrap)

    p = sub.add_parser("history", help=_("recent notifications"))
    p.add_argument("-n", "--limit", type=int, default=20)
    p.set_defaults(func=cmd_history)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except RuntimeError as error:
        print(_("error: {error}", error=error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

"""Notice when a heavy GPU job (training, generation, a model server) ends.

Browsers and desktop apps come and go as GPU processes too, so a vanished
process alone means nothing. A job counts as finished when a GPU process that
ran for a while is gone and, at the same time, VRAM use fell by a lot. That works
on Windows as well, where per-process VRAM is reported as N/A.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import PurePath

from ailang import Messages

from .core import Notification

_ = Messages("ainotify")

# Background tools run under pythonw: without this every child process
# (nvidia-smi, PowerShell) would flash a console window.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class Reading:
    used_mib: int
    processes: dict[int, str]       # pid -> process name


def read_gpu() -> Reading | None:
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None

    def query(args: list[str]) -> list[str] | None:
        try:
            out = subprocess.run(creationflags=NO_WINDOW, args=[exe, *args, "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return out.stdout.splitlines() if out.returncode == 0 else None

    used = query(["--query-gpu=memory.used", "--id=0"])
    apps = query(["--query-compute-apps=pid,process_name"])
    if not used or apps is None or not used[0].strip().isdigit():
        return None
    processes = {}
    for line in apps:
        pid, _comma, name = line.partition(",")
        if pid.strip().isdigit():
            processes[int(pid)] = PurePath(name.strip().replace("\\", "/")).name or name.strip()
    return Reading(used_mib=int(used[0]), processes=processes)


@dataclass
class GpuWatcher:
    drop_mib: int = 2048            # VRAM that must be freed for a "job finished"
    min_runtime: float = 60.0       # ignore processes that lived shorter than this
    window: int = 6                 # readings to look back for the peak
    first_seen: dict[int, float] = field(default_factory=dict)
    names: dict[int, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.recent: deque = deque(maxlen=self.window)

    def step(self, reading: Reading, now: float | None = None) -> Notification | None:
        now = time.monotonic() if now is None else now
        gone = [pid for pid in self.first_seen if pid not in reading.processes]
        long_gone = [pid for pid in gone if now - self.first_seen[pid] >= self.min_runtime]
        peak = max(self.recent, default=reading.used_mib)
        freed = peak - reading.used_mib

        note = None
        if long_gone and freed >= self.drop_mib:
            names = sorted({self.names.get(pid, str(pid)) for pid in long_gone})
            runtime = max(now - self.first_seen[pid] for pid in long_gone)
            note = Notification(
                title=_("GPU job finished"),
                body=_("{names} ended after about {duration} and freed {mib} MiB of VRAM.",
                       names=", ".join(names), duration=_duration(runtime), mib=f"{freed:,}"),
                level="success", source="gpu",
            )
            self.recent.clear()  # don't report the same drop twice
        for pid in gone:
            self.first_seen.pop(pid, None)
            self.names.pop(pid, None)
        for pid, name in reading.processes.items():
            self.first_seen.setdefault(pid, now)
            self.names[pid] = name
        self.recent.append(reading.used_mib)
        return note


def _duration(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 60:
        return _("{minutes} min", minutes=max(minutes, 1))
    return _("{hours} h {minutes} min", hours=minutes // 60, minutes=minutes % 60)


def watch(show, stop, interval: float = 10.0, watcher: GpuWatcher | None = None) -> None:
    """Poll until `stop` (a threading.Event) is set."""
    watcher = watcher or GpuWatcher()
    while not stop.wait(interval):
        reading = read_gpu()
        if reading is None:
            continue
        note = watcher.step(reading)
        if note:
            show(note)

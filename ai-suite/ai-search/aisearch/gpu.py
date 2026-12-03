"""Is another program's AI work holding the GPU right now?

Browsers and desktop apps also show up as GPU processes, using a few hundred MiB
each, so "any other process" is not a useful test. The GPU counts as busy when
free VRAM is too low for our model, or when another process holds a lot of VRAM.
Windows (WDDM) often reports per-process memory as N/A, so free VRAM is the
check that works everywhere.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass

from ailang import Messages

_ = Messages("aisearch")

# Background tools run under pythonw: without this every child process
# (nvidia-smi, PowerShell) would flash a console window.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class GpuState:
    free_mib: int | None
    heavy_pids: list[int]


def _smi(args: list[str]) -> list[str] | None:
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    try:
        result = subprocess.run(creationflags=NO_WINDOW, args=[exe, *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _int(text: str) -> int | None:
    text = text.strip()
    return int(text) if text.isdigit() else None


def read_state(heavy_mib: int, gpu_index: int = 0) -> GpuState | None:
    """GPU state, or None when nvidia-smi isn't available."""
    lines = _smi(["--query-gpu=memory.free", "--format=csv,noheader,nounits", f"--id={gpu_index}"])
    if lines is None:
        return None
    free = _int(lines[0]) if lines else None
    heavy: list[int] = []
    me = os.getpid()
    for line in _smi(["--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"]) or []:
        parts = line.split(",")
        if len(parts) != 2:
            continue
        pid, used = _int(parts[0]), _int(parts[1])
        if pid is not None and pid != me and used is not None and used >= heavy_mib:
            heavy.append(pid)
    return GpuState(free_mib=free, heavy_pids=heavy)


def busy_reason(min_free_mib: int, heavy_mib: int) -> str | None:
    """Why indexing should wait, or None to go ahead."""
    state = read_state(heavy_mib)
    if state is None:
        return None
    if state.heavy_pids:
        return _("process {pids} uses {mib}+ MiB of VRAM", pids=", ".join(map(str, state.heavy_pids)), mib=heavy_mib)
    if state.free_mib is not None and state.free_mib < min_free_mib:
        return _("only {free} MiB of VRAM free (need {need})", free=state.free_mib, need=min_free_mib)
    return None

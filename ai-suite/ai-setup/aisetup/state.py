"""What is switched on right now, read on Windows (empty elsewhere)."""

from __future__ import annotations

import json
import subprocess
import sys

from aidiag.collect import read_gpu, run_powershell
from ailang import Messages

from .catalog import CUSTOM_SERVICES, start_name

_ = Messages("aisetup")

# Services behind the Atlas toggles this build switches off, so the AI sees their real state.
TOGGLE_SERVICES = {
    "Bluetooth": "bthserv", "Printing": "Spooler", "LanmanWorkstation": "LanmanWorkstation",
    "NetworkDiscovery": "FDResPub", "SuperFetch": "SysMain", "Indexing": "WSearch",
    "FileSharing": "LanmanServer", "Location": "lfsvc",
}

PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
$names = '__NAMES__' -split ','
$services = @{}
foreach ($n in $names) {
    $v = (Get-ItemProperty -LiteralPath "HKLM:\SYSTEM\CurrentControlSet\Services\$n").Start
    if ($null -ne $v) { $services[$n] = [int]$v }
}
$hyper = 'unknown'
$bcd = & bcdedit.exe /enum '{current}' 2>$null
if ($LASTEXITCODE -eq 0) {
    $line = $bcd | Where-Object { $_ -match '^\s*hypervisorlaunchtype\s+' } | Select-Object -First 1
    $hyper = if ($line) { ($line -split '\s+', 2)[1].Trim().ToLower() } else { 'not set' }
}
$os = Get-CimInstance Win32_OperatingSystem
[pscustomobject]@{
    services = $services; hypervisor = $hyper
    ram_total_mib = [int]($os.TotalVisibleMemorySize / 1024); ram_free_mib = [int]($os.FreePhysicalMemory / 1024)
} | ConvertTo-Json -Depth 3 -Compress
"""


def read_state() -> dict:
    if sys.platform != "win32":
        return {}
    names = ",".join(list(CUSTOM_SERVICES) + list(TOGGLE_SERVICES.values()))
    try:
        out = run_powershell(PS.replace("__NAMES__", names), timeout=60)
        state = json.loads(out.stdout) if out.returncode == 0 and out.stdout.strip() else {}
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        state = {}
    state["gpu"] = read_gpu()
    return state


def state_text(state: dict) -> str:
    """For the AI's instructions and /state, in the user's language (values as Windows reports them)."""
    if not state:
        return _("(couldn't read this PC's state)")
    starts = {k.lower(): v for k, v in (state.get("services") or {}).items()}
    lines = []
    toggles = [f"{toggle}: {start_name(starts.get(svc.lower()))}" for toggle, svc in TOGGLE_SERVICES.items()]
    lines.append("- " + _("Services behind Atlas's toggles: {services}", services=", ".join(toggles)))
    lines.append("- " + _("Hypervisor: {setting}", setting=state.get("hypervisor", "?")))
    if state.get("ram_total_mib"):
        lines.append("- " + _("Memory: {free} / {total} MiB free", free=state["ram_free_mib"], total=state["ram_total_mib"]))
    gpu = state.get("gpu")
    if gpu:
        lines.append("- " + _("GPU: {name} VRAM {free} / {total} MiB free", name=gpu["name"],
                              free=gpu["vram_free_mib"], total=gpu["vram_total_mib"]))
    return "\n".join(lines)

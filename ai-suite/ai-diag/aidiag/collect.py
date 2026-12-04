"""Collect a snapshot of the PC's state on Windows.

A snapshot is plain JSON, so it can be saved, sent to another PC and analysed
there (`aidiag collect -o snap.json`, then `aidiag check --snapshot snap.json`).
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import _

# Background tools run under pythonw: without this every child process
# (nvidia-smi, PowerShell) would flash a console window.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def powershell_argv(script: str) -> list[str]:
    """Command line that runs a script in Windows PowerShell 5.1.

    -EncodedCommand, not "-Command -": fed through stdin, PowerShell runs the text line by
    line and silently drops a multi-line statement at the end, so the JSON never comes out
    (exit code 0, no output)."""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-EncodedCommand", encoded]


def run_powershell(script: str, timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(powershell_argv(script), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, creationflags=NO_WINDOW)

# One PowerShell run (Windows PowerShell 5.1 compatible) that prints one JSON object.
PS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
$hours = __HOURS__

$live = @{}
foreach ($s in Get-Service) { $live[$s.Name.ToLower()] = $s }
$services = foreach ($key in Get-ChildItem 'HKLM:\SYSTEM\CurrentControlSet\Services') {
    $p = Get-ItemProperty -LiteralPath $key.PSPath
    if ($null -eq $p.Start -or $null -eq $p.Type) { continue }
    $name = $key.PSChildName
    $l = $live[$name.ToLower()]
    $display = if ($l) { $l.DisplayName } else { [string]$p.DisplayName }
    $status = if ($l) { [string]$l.Status } else { $null }
    [pscustomobject]@{
        name = $name; display_name = $display; type = [int]$p.Type; start = [int]$p.Start
        status = $status; depends_on = @($p.DependOnService | Where-Object { $_ })
    }
}

$since = (Get-Date).AddHours(-$hours)
$filter = @{ LogName = @('System', 'Application'); Level = @(1, 2, 3); StartTime = $since }
$events = Get-WinEvent -FilterHashtable $filter -MaxEvents 3000 | ForEach-Object {
    $m = $_.Message
    if ($m -and $m.Length -gt 600) { $m = $m.Substring(0, 600) }
    # A service event's text names the service by its display name, sometimes in English or as
    # its key name; the key name itself is in the event's binary data (UTF-16).
    $key = $null
    if ($_.ProviderName -eq 'Service Control Manager') {
        $hex = [string]([xml]$_.ToXml()).Event.EventData.Binary
        if ($hex -and $hex.Length % 4 -eq 0) {
            $bytes = [byte[]]@(for ($i = 0; $i -lt $hex.Length; $i += 2) { [Convert]::ToByte($hex.Substring($i, 2), 16) })
            $key = ([Text.Encoding]::Unicode.GetString($bytes) -split "[`0/]")[0]
        }
    }
    [pscustomobject]@{
        time = $_.TimeCreated.ToString('o'); log = $_.LogName; provider = $_.ProviderName
        id = $_.Id; level = [int]$_.Level; message = $m
        data = @($_.Properties | ForEach-Object { [string]$_.Value }); service = $key
    }
}

$toggles = @{}
foreach ($k in Get-ChildItem 'HKLM:\SOFTWARE\AtlasOS\Services') {
    $v = (Get-ItemProperty -LiteralPath $k.PSPath).state
    if ($null -ne $v) { $toggles[$k.PSChildName] = [int]$v }
}

$hyper = $null
$bcd = & bcdedit.exe /enum '{current}' 2>$null
if ($LASTEXITCODE -eq 0) {
    $line = $bcd | Where-Object { $_ -match '^\s*hypervisorlaunchtype\s+' } | Select-Object -First 1
    $hyper = if ($line) { ($line -split '\s+', 2)[1].Trim().ToLower() } else { 'not set' }
}

$os = Get-CimInstance Win32_OperatingSystem
$gd = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\GraphicsDrivers'
[pscustomobject]@{
    computer = $env:COMPUTERNAME
    os = [pscustomobject]@{ caption = $os.Caption; version = $os.Version; build = $os.BuildNumber }
    services = @($services)
    events = @($events)
    atlas_toggles = $toggles
    hypervisor = $hyper
    tdr_delay = $gd.TdrDelay
    defender_present = [bool](Get-Service -Name WinDefend)
} | ConvertTo-Json -Depth 5 -Compress
"""

BACKUP_SECTION = re.compile(r"^\[HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Services\\([^\]\\]+)\]$", re.I)
BACKUP_START = re.compile(r'^"Start"=dword:([0-9a-fA-F]{8})$')


def parse_services_backup(text: str) -> dict[str, int]:
    """Start values from Atlas's winServices.reg (one Start DWORD per service)."""
    result: dict[str, int] = {}
    current = None
    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        section = BACKUP_SECTION.match(line)
        if section:
            current = section.group(1)
            continue
        start = BACKUP_START.match(line)
        if start and current:
            result[current] = int(start.group(1), 16)
    return result


def read_services_backup(path: Path) -> dict[str, int] | None:
    if not path.exists():
        return None
    data = path.read_bytes()
    text = data.decode("utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else data.decode("utf-8-sig")
    return parse_services_backup(text)


def read_gpu() -> dict | None:
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    try:
        out = subprocess.run(creationflags=NO_WINDOW, args=
            [exe, "--query-gpu=name,driver_version,memory.total,memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0 or not out.stdout.strip():
        return None
    name, driver, total, free = [p.strip() for p in out.stdout.splitlines()[0].split(",")]
    return {"name": name, "driver": driver, "vram_total_mib": int(total), "vram_free_mib": int(free)}


def atlas_changed_at(windir: Path) -> str | None:
    """When Atlas last changed this PC: the newest file in its install logs (ISO 8601, UTC)."""
    logs = windir / "AtlasModules" / "Logs" / "install"
    try:
        newest = max((p.stat().st_mtime for p in logs.iterdir() if p.is_file()), default=None)
    except OSError:
        return None
    return datetime.fromtimestamp(newest, timezone.utc).isoformat() if newest else None


def collect(hours: int = 24) -> dict:
    if sys.platform != "win32":
        raise RuntimeError(_("collect runs on Windows. Elsewhere, pass a saved snapshot with --snapshot."))
    script = PS_SCRIPT.replace("__HOURS__", str(int(hours)))
    result = run_powershell(script, timeout=600)
    if result.returncode != 0 or not result.stdout.strip():
        detail = result.stderr.strip()[:500] or _("exit code {code}, no output", code=result.returncode)
        raise RuntimeError(_("PowerShell failed: {detail}", detail=detail))
    snapshot = json.loads(result.stdout)
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    snapshot["defaults"] = read_services_backup(windir / "AtlasModules" / "Other" / "winServices.reg")
    snapshot["atlas_changed"] = atlas_changed_at(windir)
    snapshot["gpu"] = read_gpu()
    snapshot["hours"] = hours
    snapshot["collected_at"] = datetime.now(timezone.utc).isoformat()
    for key in ("services", "events"):  # ConvertTo-Json turns a one-item array into an object
        if isinstance(snapshot.get(key), dict):
            snapshot[key] = [snapshot[key]]
        snapshot.setdefault(key, [])
        snapshot[key] = snapshot[key] or []
    for service in snapshot["services"]:
        deps = service.get("depends_on") or []
        service["depends_on"] = [deps] if isinstance(deps, str) else deps
    for event in snapshot["events"]:
        data = event.get("data") or []
        event["data"] = [data] if isinstance(data, str) else data
    if not isinstance(snapshot.get("atlas_toggles"), dict):
        snapshot["atlas_toggles"] = {}
    return snapshot

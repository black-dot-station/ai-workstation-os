"""Rule-based checks: cheap, exact, and run before any LLM."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from dataclasses import dataclass, field

from . import _
from .knowledge import NOISE, TOGGLE_ENABLE, effect, revert_command, template_name

# Service Start values, in English; start_name() shows them in the user's language.
START_NAMES = {0: "Boot", 1: "System", 2: "Automatic", 3: "Manual", 4: "Disabled"}
# Win32 service types (own or shared process, including per-user templates); drivers are 1 and 2.
SERVICE_TYPE_MASK = 0x30

SCM = "Service Control Manager"
# SCM events whose first insertion string is the failing service's display name.
SCM_FAILURES = {7000, 7001, 7009, 7011, 7022, 7023, 7024, 7031, 7034, 7038, 7043}
TDR_EVENTS = {("Display", 4101), ("nvlddmkm", 13), ("nvlddmkm", 14), ("nvlddmkm", 109), ("nvlddmkm", 153)}
DISK_EVENTS = {("disk", 7), ("disk", 51), ("disk", 153), ("Ntfs", 55), ("Ntfs", 98),
               ("Microsoft-Windows-Ntfs", 55), ("Microsoft-Windows-Ntfs", 98)}
WHEA = "Microsoft-Windows-WHEA-Logger"
KERNEL_POWER = "Microsoft-Windows-Kernel-Power"


def start_name(start) -> str | None:
    """A service Start value as the user reads it (4 -> "Disabled"); None when it has no name."""
    return _(START_NAMES[start]) if start in START_NAMES else None


@dataclass
class Finding:
    severity: str          # error | warning | info
    kind: str
    title: str
    detail: str = ""
    services: list[str] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)
    count: int = 1
    last_seen: str | None = None


@dataclass
class Analysis:
    findings: list[Finding]
    changed: list[dict]          # services whose Start differs from the Windows default
    top_errors: list[dict]       # repeated events not explained by a rule


class Index:
    """Lookups over the snapshot's services."""

    def __init__(self, snapshot: dict) -> None:
        self.services = snapshot.get("services") or []
        self.by_name = {s["name"].lower(): s for s in self.services}
        self.by_display = {}
        for s in self.services:
            if s.get("display_name"):
                self.by_display.setdefault(s["display_name"].lower(), s)
                # Per-user instance display names end in "_3b2c1" too.
                self.by_display.setdefault(template_name(s["display_name"]).lower(), s)
        self.defaults = {k.lower(): v for k, v in (snapshot.get("defaults") or {}).items()}

    def get(self, name: str) -> dict | None:
        return self.by_name.get(name.lower()) or self.by_name.get(template_name(name).lower())

    def resolve_display(self, display: str) -> dict | None:
        key = display.strip().lower()
        return self.by_display.get(key) or self.by_display.get(template_name(key)) or self.get(display)

    def default_start(self, name: str) -> int | None:
        return self.defaults.get(name.lower(), self.defaults.get(template_name(name).lower()))

    def disabled(self, name: str) -> bool:
        service = self.get(name)
        return service is not None and service.get("start") == 4

    def fix_for(self, name: str) -> str | None:
        service = self.get(name)
        if service is None:
            return None
        default = self.default_start(service["name"])
        if default is None or default == service.get("start"):
            default = 3 if service.get("start") == 4 else None  # unknown default: Manual is the safe bet
        return revert_command(service["name"], default) if default is not None else None


def _changed_services(idx: Index) -> list[dict]:
    changed = []
    for service in idx.services:
        start = service.get("start")
        default = idx.default_start(service["name"])
        if idx.defaults:
            if default is None or default == start:
                continue
        elif start != 4 or not (service.get("type", 0) & SERVICE_TYPE_MASK):
            continue  # no backup: report disabled services only
        changed.append({
            "name": service["name"],
            "display_name": service.get("display_name"),
            "start": start,
            "default": default,
            "effect": effect(service["name"]),
        })
    return sorted(changed, key=lambda c: (c["effect"] is None, c["name"].lower()))


def _broken_dependencies(idx: Index) -> list[Finding]:
    findings = []
    for service in idx.services:
        if service.get("start") not in (0, 1, 2, 3) or not (service.get("type", 0) & SERVICE_TYPE_MASK):
            continue
        dead = [d for d in service.get("depends_on") or [] if not d.startswith("+") and idx.disabled(d)]
        if not dead:
            continue
        automatic = service.get("start") in (0, 1, 2)
        findings.append(Finding(
            severity="warning" if automatic else "info",
            kind="broken-dependency",
            title=_("{service} depends on disabled {deps}",
                    service=service.get("display_name") or service["name"], deps=", ".join(dead)),
            detail=(_("It starts automatically, so it must be failing to start.") if automatic
                    else _("It starts manually, so it fails only when something tries to use it.")),
            services=[service["name"], *dead],
            fixes=[f for d in dead if (f := idx.fix_for(d))],
        ))
    return findings


def _event_key(event: dict) -> tuple[str, int]:
    return event.get("provider") or "", int(event.get("id") or 0)


def _when(text: str | None) -> datetime | None:
    """An event or snapshot time (ISO 8601 with an offset), or None when it can't be read."""
    try:
        when = datetime.fromisoformat(text or "")
    except ValueError:
        return None
    return when if when.tzinfo else None


def _since(group: list[dict], start: datetime) -> list[dict]:
    """The events from start on; one without a readable time is kept."""
    return [e for e in group if (when := _when(e.get("time"))) is None or when >= start]


def analyse(snapshot: dict) -> Analysis:
    idx = Index(snapshot)
    findings: list[Finding] = []
    explained: set[int] = set()
    events = snapshot.get("events") or []

    findings += _broken_dependencies(idx)

    # Service start failures, linked to what was disabled.
    scm: dict[str, list[dict]] = defaultdict(list)
    for i, event in enumerate(events):
        provider, eid = _event_key(event)
        if provider == SCM and eid in SCM_FAILURES and event.get("data"):
            scm[event.get("service") or event["data"][0]].append(event)
            explained.add(i)
    # When Atlas last changed this PC (its install logs). A service it disabled may have failed
    # before or while it was being disabled; those failures are not a problem now.
    atlas_changed = _when(snapshot.get("atlas_changed"))
    for key, group in scm.items():
        display = group[0]["data"][0]
        service = (idx.get(key) if group[0].get("service") else None) or idx.resolve_display(display)
        name = service["name"] if service else display
        # Shown by its display name in this PC's language, whatever the event's text called it.
        shown = (service.get("display_name") if service else None) or display
        dead = []
        if service:
            dead = [d for d in service.get("depends_on") or [] if not d.startswith("+") and idx.disabled(d)]
        if any(_event_key(e)[1] == 7001 for e in group):
            for e in group:
                if len(e.get("data", [])) > 1:
                    dep = idx.resolve_display(e["data"][1])
                    if dep and dep.get("start") == 4 and dep["name"] not in dead:
                        dead.append(dep["name"])
        disabled_self = service is not None and service.get("start") == 4
        template = template_name(name)
        if template != name and idx.disabled(template):
            # A per-user instance whose template is disabled: the template is the change.
            disabled_self, name = True, idx.get(template)["name"]
        if atlas_changed and (dead or disabled_self):
            group = _since(group, atlas_changed)
            if not group:
                continue
        cause = ""
        fixes = []
        if dead:
            cause = _("Likely cause: its dependency {deps} is disabled.", deps=", ".join(dead))
            fixes = [f for d in dead if (f := idx.fix_for(d))]
        elif disabled_self:
            cause = _("The service itself is disabled, but something is trying to start it.")
            fixes = [f for f in [idx.fix_for(name)] if f]
        impact = effect(name)
        findings.append(Finding(
            severity="error" if (dead or disabled_self) else "warning",
            kind="service-failure",
            title=_("Service {service} failed to start or stopped working (×{count})", service=shown, count=len(group)),
            detail=cause + (" " + _("Impact: {effect}", effect=impact) if impact else ""),
            services=[name, *dead],
            fixes=fixes,
            count=len(group),
            last_seen=max(e.get("time") or "" for e in group),
        ))

    # GPU driver resets: the classic failure for long CUDA work on the display GPU.
    tdr = [i for i, e in enumerate(events) if _event_key(e) in TDR_EVENTS]
    if tdr:
        explained.update(tdr)
        delay = snapshot.get("tdr_delay")
        fixes = []
        if not delay or int(delay) < 10:
            fixes.append(r'reg add "HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers" /v TdrDelay /t REG_DWORD /d 60 /f')
        findings.append(Finding(
            severity="error", kind="gpu-tdr",
            title=_("The GPU driver is being reset after timeouts (TDR, ×{count})", count=len(tdr)),
            detail=_("By default Windows resets a GPU that doesn't respond for 2 seconds. Heavy CUDA work on the GPU "
                     "that drives the display easily triggers it. Current TdrDelay: {delay}. The real fix is to move "
                     "the display to the integrated GPU.", delay=delay if delay else _("not set (2 seconds)")),
            fixes=fixes, count=len(tdr),
            last_seen=max(events[i].get("time") or "" for i in tdr),
        ))

    # Hardware and power.
    whea = [i for i, e in enumerate(events) if e.get("provider") == WHEA]
    if whea:
        explained.update(whea)
        findings.append(Finding(
            severity="error", kind="hardware",
            title=_("Hardware errors were logged (WHEA, ×{count})", count=len(whea)),
            detail=_("Errors from the CPU, memory or PCIe (the GPU's link). Settings changes don't cause them. "
                     "Suspect overclocking, XMP/EXPO, riser cables or the power supply."),
            count=len(whea), last_seen=max(events[i].get("time") or "" for i in whea),
        ))
    power = [i for i, e in enumerate(events) if _event_key(e) == (KERNEL_POWER, 41)]
    if power:
        explained.update(power)
        findings.append(Finding(
            severity="error", kind="unexpected-shutdown",
            title=_("Unexpected shutdowns (Kernel-Power 41, ×{count})", count=len(power)),
            detail=_("If it goes down under heavy GPU load, suspect the power supply's capacity or the GPU's "
                     "momentary power spikes. If it was a blue screen, look in C:\\Windows\\Minidump."),
            count=len(power), last_seen=max(events[i].get("time") or "" for i in power),
        ))
    disk = [i for i, e in enumerate(events) if _event_key(e) in DISK_EVENTS]
    if disk:
        explained.update(disk)
        findings.append(Finding(
            severity="error", kind="storage",
            title=_("Disk or file system errors (×{count})", count=len(disk)),
            detail=_("A failing SSD, a cable, or a damaged file system. Not related to settings changes."),
            count=len(disk), last_seen=max(events[i].get("time") or "" for i in disk),
        ))

    # App crashes and hangs, grouped by app and faulting module.
    crashes: Counter = Counter()
    last: dict = {}
    for i, event in enumerate(events):
        provider, eid = _event_key(event)
        data = event.get("data") or []
        if provider == "Application Error" and eid == 1000 and data:
            key = (data[0], data[3] if len(data) > 3 else "?", "crash")
        elif provider == "Application Hang" and eid == 1002 and data:
            key = (data[0], "-", "hang")
        else:
            continue
        explained.add(i)
        crashes[key] += 1
        last[key] = max(last.get(key, ""), event.get("time") or "")
    for (app, module, what), count in crashes.most_common():
        findings.append(Finding(
            severity="warning", kind="app-crash",
            title=(_("{app} crashed (×{count}, module: {module})", app=app, count=count, module=module)
                   if what == "crash" else
                   _("{app} stopped responding (×{count}, module: {module})", app=app, count=count, module=module)),
            count=count, last_seen=last[(app, module, what)],
        ))

    # Atlas toggles that are off, so the user knows the launcher that undoes each.
    off = [name for name, state in (snapshot.get("atlas_toggles") or {}).items() if state == 0 and name in TOGGLE_ENABLE]
    if off:
        findings.append(Finding(
            severity="info", kind="atlas-toggles",
            title=_("Features turned off with Atlas toggles: {features}", features=", ".join(sorted(off))),
            detail=_("To turn them back on, run these files in the AtlasDesktop folder."),
            fixes=[TOGGLE_ENABLE[n] for n in sorted(off)],
        ))

    if snapshot.get("hypervisor") == "off":
        findings.append(Finding(
            severity="info", kind="hypervisor",
            title=_("The hypervisor is set not to start"),
            detail=_("WSL2, Docker Desktop, Hyper-V, Windows Sandbox and some Android emulators don't work."),
            fixes=["bcdedit /set hypervisorlaunchtype auto"],
        ))

    # Whatever else repeats.
    rest: Counter = Counter()
    sample: dict = {}
    for i, event in enumerate(events):
        key = _event_key(event)
        if i in explained or key in NOISE or event.get("level") not in (1, 2):
            continue
        rest[key] += 1
        sample[key] = event
    top_errors = [
        {"provider": p, "id": eid, "count": n, "last_seen": sample[(p, eid)].get("time"),
         "message": (sample[(p, eid)].get("message") or "")[:300]}
        for (p, eid), n in rest.most_common(15)
    ]

    order = {"error": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (order[f.severity], -f.count))
    return Analysis(findings=findings, changed=_changed_services(idx), top_errors=top_errors)

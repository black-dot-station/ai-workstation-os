"""Everything the assistant may do. The LLM can only pick ids from this list.

- Atlas's own launchers in %WINDIR%\\AtlasDesktop (they handle admin rights and
  record the choice themselves).
- The services this build turned off without an Atlas launcher
  (disable-ai-workstation-extras), put back to their Windows start type.
- A few settings of the AI suite.

Texts are in English here; the builders translate them, so an Action holds the text
shown to the user and the AI. Atlas's file and folder names stay as Atlas ships them.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from aidiag.knowledge import effect
from ailang import Messages

_ = Messages("aisetup")

STUB = re.compile(r'Invoke-AtlasToggleLauncher\.cmd"\s+(\S+)\s+(\S+)', re.I)

# Launchers that weaken security or change how Windows boots.
# Keys match the launcher's path; the warnings are English, shown through _().
RISKY = {
    "mitigations": "Changes the CPU vulnerability mitigations. This lowers security.",
    "none (security risk)": "Without the shortcut arrow, a fake shortcut is harder to spot.",
    "defender": "Switches Microsoft Defender.",
    "vbs": "Switches core isolation (VBS). Needs a restart.",
    "boot configuration": "Changes the boot settings.",
    "windows updates": "Switches Windows Update.",
    "safe mode": "Changes the Safe Mode boot setting. The next restart may go into Safe Mode.",
}

# Services that disable-ai-workstation-extras sets to Disabled, with the Windows
# start type used when Atlas's backup (winServices.reg) has no value: 2 automatic, 3 manual.
CUSTOM_SERVICES: dict[str, int] = {
    "WpnService": 2, "WpnUserService": 2, "cbdhsvc": 3, "CDPUserSvc": 2, "OneSyncSvc": 2,
    "DPS": 2, "WdiServiceHost": 3, "WdiSystemHost": 3, "TrkWks": 2, "DusmSvc": 2,
    "XblAuthManager": 3, "XblGameSave": 3, "XboxNetApiSvc": 3, "XboxGipSvc": 3, "iphlpsvc": 2, "NcaSvc": 3,
    "SensorService": 3, "SensrSvc": 3, "SensorDataService": 3, "SCardSvr": 3, "ScDeviceEnum": 3,
    "CertPropSvc": 3, "stisvc": 3, "WSAIFabricSvc": 3, "WbioSrvc": 3, "RetailDemo": 3,
    "wisvc": 3, "SEMgrSvc": 3, "WalletService": 3, "PhoneSvc": 3,
}


def start_name(start: int | None) -> str:
    """A service's start type as Windows names it, or "?"."""
    names = {4: _("Disabled"), 3: _("Manual"), 2: _("Automatic")}
    return names.get(start, "?")


@dataclass
class Action:
    id: str
    kind: str                 # atlas | service | hypervisor | search-roots | index | model | restart | diag
    label: str                # texts: in the user's language (Atlas's own names as they are)
    group: str = ""
    target: str = ""          # launcher path, service name, ...
    default: bool = False     # Atlas marks the launcher as its default choice
    toggle: str = ""          # Atlas toggle name from the launcher stub
    warning: str = ""
    note: str = ""            # what the service is for
    args_help: str = ""       # non-empty: the action takes arguments
    admin: str = ""           # who asks for admin rights
    reboot: bool = False
    readonly: bool = False    # runs without asking and the result goes back to the AI


def atlas_dir() -> Path:
    return Path(os.environ.get("WINDIR", r"C:\Windows")) / "AtlasDesktop"


def scan_atlas(root: Path) -> list[Action]:
    actions = []
    if not root.is_dir():
        return actions
    for n, path in enumerate(sorted(root.rglob("*.cmd"), key=lambda p: str(p).lower()), 1):
        rel = path.relative_to(root)
        group = "/".join(rel.parts[:-1]) or "(top)"
        try:
            stub = STUB.search(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            stub = None
        lowered = str(rel).lower()
        warning = next((_(text) for key, text in RISKY.items() if key in lowered), "")
        actions.append(Action(
            id=f"a{n}", kind="atlas", label=path.stem, group=group, target=str(path),
            default="(default)" in path.stem.lower(), toggle=stub.group(1) if stub else "",
            warning=warning, admin=_("Atlas asks when it needs them"),
        ))
    return actions


def service_actions() -> list[Action]:
    group, uac = _("Services this build turned off"), _("the Windows confirmation prompt (UAC)")
    return [
        Action(id=f"s{n}", kind="service", label=_("Turn {name} back on", name=name), group=group,
               target=name, admin=uac, reboot=True, note=effect(name) or "")
        for n, name in enumerate(CUSTOM_SERVICES, 1)
    ]


def suite_actions() -> list[Action]:
    suite = _("AI suite")
    return [
        Action(id="hv-on", kind="hypervisor", group=_("Turned off by this build"),
               label=_("Turn the hypervisor back on (needed for WSL2, Docker, Windows Sandbox and VBS)"),
               admin=_("the Windows confirmation prompt (UAC)"), reboot=True),
        Action(id="search-roots", kind="search-roots", group=suite,
               label=_("Choose the folders that meaning search indexes"),
               args_help=_("one or more absolute folder paths")),
        Action(id="index-now", kind="index", group=suite,
               label=_("Build the meaning search index now (the first time downloads a model of about 2.3 GB)")),
        Action(id="llm-model", kind="model", group=suite,
               label=_("Change the LLM used by diagnosis, proofreading and translation, and this setup "
                       "(an Ollama model name)"),
               args_help=_("one model name (e.g. gemma4:12b)")),
        Action(id="suite-restart", kind="restart", group=suite, label=_("Restart the AI suite to apply the settings")),
        Action(id="diag", kind="diag", group=_("Look into"), readonly=True,
               label=_("Diagnose problems of the last 24 hours and read the result (runs without asking)")),
    ]


def build(root: Path | None = None) -> list[Action]:
    return scan_atlas(root or atlas_dir()) + service_actions() + suite_actions()


def by_id(actions: list[Action]) -> dict[str, Action]:
    return {a.id.lower(): a for a in actions}


def search(actions: list[Action], word: str) -> list[Action]:
    word = word.lower()
    return [a for a in actions if word in f"{a.id} {a.group} {a.label} {a.target} {a.toggle} {a.note}".lower()]


def describe(action: Action) -> str:
    label = action.label
    if action.default:
        label = _("{label} (Atlas default)", label=label.replace(" (default)", ""))
    return f"{action.id}={label}"


def catalog_text(actions: list[Action], state: dict | None = None) -> str:
    """Compact list for the system prompt, grouped as in AtlasDesktop."""
    state = state or {}
    starts = {k.lower(): v for k, v in (state.get("services") or {}).items()}
    groups: dict[str, list[Action]] = {}
    for a in actions:
        groups.setdefault(a.group, []).append(a)
    lines = []
    for group, items in groups.items():
        if items[0].kind == "service":
            lines.append("### " + _("{group} (turning one back on adds a background service; admin, restart)",
                                    group=group))
            for a in items:
                status = start_name(starts.get(a.target.lower()))
                lines.append(f"- {a.id}={a.target}" + _(" [now: {status}]", status=status) + f": {a.note or '-'}")
            continue
        lines.append(f"### {group}")
        lines.append("- " + ", ".join(describe(a) for a in items)
                     + "".join(_(" [warning: {warning}]", warning=a.warning) for a in items[:1] if a.warning)
                     + "".join(_(" [arguments: {help}]", help=a.args_help)
                               for a in items if a.args_help and len(items) == 1))
        for a in items:
            if a.args_help and len(items) > 1:
                lines.append("  - " + _("arguments of {id}: {help}", id=a.id, help=a.args_help))
    return "\n".join(lines)

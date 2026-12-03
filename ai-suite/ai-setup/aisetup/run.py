"""Turn a chosen action into a fixed command, and run it.

Commands are built here from the catalog entry, never from LLM text. The only
values that come from the conversation are folder paths (search-roots) and a
model name (llm-model), and both are checked before use.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from aidiag.collect import read_services_backup
from ailang import Messages

from .catalog import CUSTOM_SERVICES, Action

_ = Messages("aisetup")

MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,100}$")
SERVICE_NAME = re.compile(r"^[A-Za-z0-9_]+$")


@dataclass
class Context:
    suite_root: Path = field(default_factory=lambda: Path(__file__).resolve().parents[2])
    python: str = sys.executable
    is_dir: Callable[[str], bool] = os.path.isdir
    search_config: Path | None = None       # default: aisearch's config.toml
    service_defaults: dict[str, int] | None = None

    def default_start(self, name: str) -> int:
        if self.service_defaults is None:
            windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
            self.service_defaults = {
                k.lower(): v for k, v in
                (read_services_backup(windir / "AtlasModules" / "Other" / "winServices.reg") or {}).items()}
        value = self.service_defaults.get(name.lower())
        return value if value in (2, 3) else CUSTOM_SERVICES.get(name, 3)


@dataclass
class Plan:
    action: Action
    args: list[str]
    summary: str                    # one line for the confirmation
    argv: list[str] | None = None   # a command to run in this console
    apply: Callable[[], str] | None = None   # or an in-process change
    after: str = ""                 # what to do next (restart, ...)


def _elevated(exe: str, args: list[str]) -> list[str]:
    """Run exe with admin rights through the UAC prompt and pass its exit code back."""
    quoted = ",".join("'" + a.replace("'", "''") + "'" for a in args)
    script = (f"$p = Start-Process -FilePath '{exe}' -ArgumentList @({quoted}) -Verb RunAs -Wait -PassThru "
              "-WindowStyle Hidden; exit $p.ExitCode")
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script]


def set_search_roots(path: Path, roots: list[str]) -> str:
    from aisearch.config import _toml_value, write_default

    if not path.exists():
        write_default(path)
    text = path.read_text(encoding="utf-8")
    new = f"roots = {_toml_value(roots)}"
    pattern = re.compile(r"^roots\s*=\s*\[.*?^\]|^roots\s*=\s*\[[^\n]*\]", re.M | re.S)
    text, count = pattern.subn(lambda _match: new, text, count=1)
    if count == 0:
        text = text.rstrip("\n") + "\n" + new + "\n"
    path.write_text(text, encoding="utf-8")
    return _("Set roots in {path} to {count} folders", path=path, count=len(roots))


def make_plan(action: Action, args: list[str], ctx: Context) -> Plan:
    """Raises ValueError when the arguments don't fit the action."""
    if not action.args_help and args:
        args = []                      # extra arguments are ignored, never passed on
    kind = action.kind
    if kind == "atlas":
        comspec = os.environ.get("ComSpec", r"C:\Windows\System32\cmd.exe")
        return Plan(action, args, _('Atlas\'s "{label}" ({group})', label=action.label, group=action.group),
                    argv=[comspec, "/c", "call", action.target],
                    after=_("If Atlas tells you to restart or sign out, do so."))
    if kind == "service":
        name = action.target
        if not SERVICE_NAME.match(name):
            raise ValueError(name)
        start = ctx.default_start(name)
        key = f"HKLM\\SYSTEM\\CurrentControlSet\\Services\\{name}"
        return Plan(action, args, _('Set the startup type of service {name} back to "{start}"', name=name,
                                    start=_("Automatic") if start == 2 else _("Manual")),
                    argv=_elevated("reg.exe", ["add", key, "/v", "Start", "/t", "REG_DWORD", "/d", str(start), "/f"]),
                    after=_("Takes effect after a restart."))
    if kind == "hypervisor":
        return Plan(action, args, _("Load the hypervisor at startup ({command})",
                                    command="bcdedit /set hypervisorlaunchtype auto"),
                    argv=_elevated("bcdedit.exe", ["/set", "hypervisorlaunchtype", "auto"]),
                    after=_("Takes effect after a restart. GPU performance may drop slightly."))
    if kind == "search-roots":
        roots = [a.strip().strip('"') for a in args if a.strip()]
        if not roots:
            raise ValueError(_("No folder given"))
        missing = [r for r in roots if not (os.path.isabs(r) or re.match(r"^[A-Za-z]:\\", r)) or not ctx.is_dir(r)]
        if missing:
            raise ValueError(_("Folders not found: {folders}", folders=", ".join(missing)))
        path = ctx.search_config
        if path is None:
            from aisearch.config import Config
            path = Config().config_path
        return Plan(action, roots, _("Make meaning search index these folders: {folders}", folders=", ".join(roots)),
                    apply=lambda: set_search_roots(path, roots),
                    after=_("The index is built at the next 3:00. To build it now, run index-now."))
    if kind == "index":
        return Plan(action, args, _("Build the meaning search index (this window waits until it is done)"),
                    argv=[ctx.python, "-m", "aisearch.cli", "index"])
    if kind == "model":
        if len(args) != 1 or not MODEL_NAME.match(args[0]):
            raise ValueError(_("Give one model name (e.g. gemma4:12b)"))
        model = args[0]
        script = (f"[Environment]::SetEnvironmentVariable('AISUITE_MODEL', '{model}', 'User'); "
                  f"if (Get-Command ollama -ErrorAction SilentlyContinue) {{ ollama pull '{model}' }}")
        return Plan(action, [model], _("Use {model} as the LLM (sets the user environment variable AISUITE_MODEL "
                                       "and gets the model with Ollama)", model=model),
                    argv=["powershell.exe", "-NoLogo", "-NoProfile", "-Command", script],
                    after=_("suite-restart applies it to the tools that are running."))
    if kind == "restart":
        return Plan(action, args, _("Restart the AI suite"),
                    argv=["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                          str(ctx.suite_root / "windows" / "aisuite.ps1"), "restart"])
    if kind == "diag":
        return Plan(action, args, _("Diagnose the last 24 hours"), apply=run_diagnosis)
    raise ValueError(f"unknown kind {kind}")


def run_diagnosis() -> str:
    from aidiag.collect import collect
    from aidiag.rules import analyse

    analysis = analyse(collect(24))
    lines = []
    for f in analysis.findings[:12]:
        lines.append(f"[{f.severity}] {f.title}" + (f" — {f.detail}" if f.detail else ""))
    for e in analysis.top_errors[:5]:
        lines.append(_("[repeated error] {provider} ID {id} ×{count}: {message}", provider=e["provider"], id=e["id"],
                       count=e["count"], message=e["message"][:160]))
    return "\n".join(lines) or _("No problems found.")


def execute(plan: Plan, dry_run: bool = False) -> tuple[bool, str]:
    if dry_run:
        shown = subprocess.list2cmdline(plan.argv) if plan.argv else _("(a change to a settings file)")
        return True, _("(dry run: nothing was actually run) {command}", command=shown)
    if plan.apply is not None:
        try:
            return True, plan.apply()
        except Exception as error:  # report anything back into the chat
            return False, f"{type(error).__name__}: {error}"
    try:
        result = subprocess.run(plan.argv)   # attached to this console: Atlas's own prompts show here
    except OSError as error:
        return False, str(error)
    if result.returncode == 0:
        return True, _("exit code {code}", code=0)
    if result.returncode == 1223 or (plan.argv and "RunAs" in plan.argv[-1] and result.returncode == 1):
        return False, _("The admin confirmation was cancelled or failed")
    return False, _("exit code {code}", code=result.returncode)

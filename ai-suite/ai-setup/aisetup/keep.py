"""What this build turns off, as features a person would name, and the plan of what to keep.

Before Atlas changes anything, the conversation (before.py) picks the features to keep.
The plan goes to %ProgramData%\\AtlasAI\\plan.json, and the Atlas package reads it during the
install: apply-disk-reduction leaves the kept capabilities in place, and apply-ai-keep-plan
puts the kept toggles and services back as Atlas and Windows ship them. The package accepts
only items its own cuts contain, so a plan can never turn anything else off or on.

Every item below must be one of those cuts; tests/test_keep.py checks it against the package.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ailang import Messages, system_language

_ = Messages("aisetup")


@dataclass(frozen=True)
class Feature:
    id: str
    label: str                       # English; shown through _()
    toggles: tuple[str, ...] = ()    # Atlas toggles that apply-memory-reduction turns off
    services: tuple[str, ...] = ()   # services that disable-ai-workstation-extras disables
    capabilities: tuple[str, ...] = ()   # prefixes apply-disk-reduction removes ("Recall": the feature)
    hypervisor: bool = False         # disable-ai-workstation-extras stops the hypervisor
    ai: str = ""                     # what the AI suite offers instead, if anything

    def text(self) -> str:
        return _(self.label) + (f" — {_(self.ai)}" if self.ai else "")


FEATURES: tuple[Feature, ...] = (
    Feature("bluetooth", "Bluetooth: wireless earphones, mice, keyboards and game controllers",
            toggles=("Bluetooth",)),
    Feature("printing", "Printing, including Print to PDF", toggles=("Printing",)),
    Feature("scanning", "Scanners, fax and WIA cameras", services=("stisvc",), capabilities=("Print.Fax.Scan~~~~",)),
    Feature("network-shares", "Shared folders and NAS on the local network (SMB), and seeing other PCs there",
            toggles=("LanmanWorkstation", "NetworkDiscovery")),
    Feature("windows-search", "Windows Search indexing (searching file contents from Start and Explorer)",
            toggles=("Indexing",), ai="AI file search replaces it (meaning search, Ctrl+Alt+C)"),
    Feature("superfetch", "SuperFetch: preloading the apps you use often (helps most on hard disks)",
            toggles=("SuperFetch",)),
    Feature("game-bar", "Xbox Game Bar, game capture and the Xbox app's sign-in and services",
            toggles=("FSOGameBar",), services=("XblAuthManager", "XblGameSave", "XboxNetApiSvc", "XboxGipSvc")),
    Feature("windows-notifications", "Windows notifications from apps",
            services=("WpnService", "WpnUserService"), ai="the AI tools show their own notifications"),
    Feature("clipboard-history", "Windows clipboard history (Win+V) and clipboard sync",
            services=("cbdhsvc",), ai="the AI clipboard history replaces it (Ctrl+Alt+V)"),
    Feature("phone-and-devices", "Phone Link, nearby sharing and connected devices", services=("CDPUserSvc", "PhoneSvc")),
    Feature("mail-sync", "Mail, Calendar and People sync in Windows apps", services=("OneSyncSvc",)),
    Feature("troubleshooters", "Windows troubleshooters and problem diagnostics",
            services=("DPS", "WdiServiceHost", "WdiSystemHost"), ai="the AI diagnosis replaces them"),
    Feature("link-tracking", "Keeping shortcuts working when files move between drives", services=("TrkWks",)),
    Feature("data-usage", "Data usage and limits for metered connections", services=("DusmSvc",)),
    Feature("ipv6-transition", "IPv6 transition (Teredo, IP-HTTPS), which some VPNs and games need",
            services=("iphlpsvc", "NcaSvc")),
    Feature("sensors", "Sensors: screen rotation, automatic brightness and presence detection",
            services=("SensorService", "SensrSvc", "SensorDataService")),
    Feature("smart-cards", "Smart cards and card readers, such as national ID or company ID cards",
            services=("SCardSvr", "ScDeviceEnum", "CertPropSvc")),
    Feature("face-fingerprint", "Windows Hello face and fingerprint sign-in (PIN and password keep working)",
            services=("WbioSrvc",), capabilities=("Hello.Face.",)),
    Feature("windows-ai", "Windows' own AI features (Copilot+ PC features)", services=("WSAIFabricSvc",),
            ai="the local AI suite does this on your GPU"),
    Feature("recall", "Recall (Copilot+ PCs only)", capabilities=("Recall",)),
    Feature("payments-nfc", "NFC payments and Wallet", services=("SEMgrSvc", "WalletService")),
    Feature("insider", "Windows Insider Program", services=("wisvc",)),
    Feature("virtualization", "WSL2, Docker Desktop, Hyper-V and Windows Sandbox (the hypervisor)", hypervisor=True),
    Feature("speech", "Voice typing, speech recognition and Narrator voices",
            capabilities=("Language.Speech~~~", "Language.TextToSpeech~~~")),
    Feature("handwriting", "Handwriting input with a pen", capabilities=("Language.Handwriting~~~",)),
    Feature("windows-ocr", "Windows' own text recognition (text actions in the Snipping Tool)",
            capabilities=("Language.OCR~~~",), ai="the AI reads text on screen instead (Ctrl+Alt+S)"),
    Feature("math-input", "Math Input Panel", capabilities=("MathRecognizer~~~~",)),
    Feature("ie-mode", "Internet Explorer mode", capabilities=("Browser.InternetExplorer~~~~",)),
    Feature("media-player", "Windows Media Player (legacy)", capabilities=("Media.WindowsMediaPlayer~~~~",)),
)
BY_ID = {f.id: f for f in FEATURES}


def plan_dir() -> Path:
    return Path(os.environ.get("ATLASAI_DIR") or Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "AtlasAI")


def plan_path() -> Path:
    return plan_dir() / "plan.json"


def make_plan(feature_ids: list[str]) -> dict:
    """The plan the Atlas package reads. Unknown ids raise KeyError."""
    chosen = [BY_ID[i] for i in dict.fromkeys(feature_ids)]
    keep = {"toggles": [], "services": [], "capabilities": [], "hypervisor": False}
    for f in chosen:
        keep["toggles"] += [t for t in f.toggles if t not in keep["toggles"]]
        keep["services"] += [s for s in f.services if s not in keep["services"]]
        keep["capabilities"] += [c for c in f.capabilities if c not in keep["capabilities"]]
        keep["hypervisor"] = keep["hypervisor"] or f.hypervisor
    return {
        "version": 1,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "language": system_language(),
        "features": [f.id for f in chosen],
        "keep": keep,
    }


def write_plan(feature_ids: list[str], path: Path | None = None) -> Path:
    path = path or plan_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(make_plan(feature_ids), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def read_plan(path: Path | None = None) -> list[str]:
    """Feature ids of an earlier plan, to start from when the conversation runs again."""
    try:
        data = json.loads((path or plan_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [i for i in data.get("features", []) if i in BY_ID]


def catalog_text() -> str:
    """The list for the AI's instructions, in English (ids are what it returns)."""
    return "\n".join(f"- {f.id}: {f.label}" + (f" [replaced: {f.ai}]" if f.ai else "") for f in FEATURES)

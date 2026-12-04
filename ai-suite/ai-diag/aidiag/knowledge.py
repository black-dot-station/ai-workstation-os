"""What each service this build turns off is for, and how to turn it back on."""

from __future__ import annotations

import re

from . import _

# Services the custom Atlas build and its toggles disable, keyed by lower-case name. The texts are
# English; effect() shows them in the user's language (aidiag/locales).
SERVICE_EFFECTS: dict[str, str] = {
    # custom: disable-ai-workstation-extras
    "wpnservice": "Push notifications. Without it app notifications don't arrive, and the notification center can become unstable",
    "wpnuserservice": "Per-user push notifications. Without it no notifications or toasts appear",
    "cbdhsvc": "Clipboard history (Win+V). Without it the history, and copying images in some apps, become unreliable",
    "cdpusersvc": "Connected devices (user). Nearby Sharing, cross-device features",
    "onesyncsvc": "Syncing mail, calendar and contacts",
    "dps": "Diagnostic policy. Troubleshooters and network diagnostics",
    "wdiservicehost": "Diagnostic Service Host",
    "wdisystemhost": "Diagnostic System Host",
    "trkwks": "Link tracking. Shortcuts to moved files break",
    "dusmsvc": "Data usage. The network data usage page",
    "xblauthmanager": "Xbox sign-in",
    "xblgamesave": "Xbox game save sync",
    "xboxnetapisvc": "Xbox networking",
    "xboxgipsvc": "Xbox accessories (some controllers)",
    "iphlpsvc": "IPv6 transition technologies (Teredo, 6to4, IP-HTTPS). NAT traversal for some VPNs and games",
    "NcaSvc": "DirectAccess connectivity status for company networks (needs IP Helper)",
    "sensorservice": "Sensors (screen rotation, automatic brightness)",
    "sensrsvc": "Sensor monitoring",
    "sensordataservice": "Sensor data",
    "scardsvr": "Smart cards",
    "scdeviceenum": "Smart card device enumeration",
    "certpropsvc": "Smart card certificate propagation",
    "stisvc": "Scanners and WIA cameras",
    "wsaifabricsvc": "Windows AI features (Copilot+ PCs). CUDA and PyTorch don't use it",
    "wbiosrvc": "Windows Hello biometrics (face, fingerprint)",
    "retaildemo": "Retail demo mode",
    "wisvc": "Windows Insider",
    "semgrsvc": "Payments and NFC",
    "walletservice": "Wallet",
    "phonesvc": "Phone service",
    # custom: apply-memory-reduction (through Atlas toggles)
    "sysmain": "SuperFetch. Preloads the apps you use often",
    "wsearch": "Windows Search. Searching from the Start menu and Explorer (aisearch replaces it)",
    "spooler": "Printing. Printers, Print to PDF",
    "printworkflowusersvc": "Print workflow",
    "lanmanworkstation": "SMB client. Shared folders, network drives, network printers",
    "fdphost": "Network discovery (Function Discovery Provider)",
    "fdrespub": "Network discovery (publishing this PC)",
    "ssdpsrv": "SSDP discovery (finding UPnP devices)",
    "upnphost": "UPnP Device Host",
    "lmhosts": "NetBIOS name resolution",
    "bthserv": "Bluetooth support",
    "bthusb": "Bluetooth USB driver",
    "bthport": "Bluetooth bus driver",
    "btagservice": "Bluetooth audio gateway",
    "bluetoothuserservice": "Bluetooth user support",
    # Atlas defaults
    "pcasvc": "Program Compatibility Assistant. Automatic compatibility fixes for old software",
    "diagtrack": "Telemetry (sending diagnostic data)",
    "lfsvc": "Location",
    "mapsbroker": "Downloaded maps",
    "netbt": "NetBIOS over TCP/IP (file sharing)",
    "cdpsvc": "Connected Devices Platform (Phone Link)",
    "windefend": "Microsoft Defender",
}

# Atlas toggles that switch a feature off, and the launcher that turns it back on
# (under C:\Windows\AtlasDesktop or the AtlasDesktop shortcut).
TOGGLE_ENABLE = {
    "SuperFetch": r"6. Advanced Configuration\Services\Superfetch\Enable SuperFetch (default).cmd",
    "Indexing": r"3. General Configuration\Search Indexing\Minimal Search Indexing (default).cmd",
    "FSOGameBar": r"3. General Configuration\FSO and Game Bar\Enable FSO and Game Bar Support (default).cmd",
    "Bluetooth": r"6. Advanced Configuration\Services\Bluetooth\Enable Bluetooth (default).cmd",
    "Printing": r"6. Advanced Configuration\Services\Printing\Enable Printing (default).cmd",
    "LanmanWorkstation": r"6. Advanced Configuration\Services\Lanman Workstation (SMB)\Enable Lanman Workstation (default).cmd",
    "NetworkDiscovery": r"6. Advanced Configuration\Services\Network Discovery\Enable Network Discovery Services (default).cmd",
    "FileSharing": r"3. General Configuration\File Sharing\Enable File Sharing.cmd",
    "Location": r"3. General Configuration\Location\Enable Location.cmd",
    "NVidiaDisplayContainer": r"6. Advanced Configuration\Services\NVIDIA Display Container\Enable NVIDIA Display Container LS (default).cmd",
}

# Event sources that are noise on almost every Windows PC.
NOISE = {
    ("Microsoft-Windows-DistributedCOM", 10016),
    ("Microsoft-Windows-DistributedCOM", 10010),
}

_INSTANCE = re.compile(r"_[0-9a-f]{4,8}$", re.I)


def template_name(name: str) -> str:
    """Per-user service instances (CDPUserSvc_3b2c1) map to their template (CDPUserSvc)."""
    return _INSTANCE.sub("", name)


def effect(name: str) -> str | None:
    """What a service is for, in the user's language; None for services this build leaves alone."""
    text = SERVICE_EFFECTS.get(template_name(name).lower())
    return _(text) if text else None


def revert_command(name: str, start: int) -> str:
    """Admin command that puts a service's Start value back; takes effect after a restart."""
    return f'reg add "HKLM\\SYSTEM\\CurrentControlSet\\Services\\{name}" /v Start /t REG_DWORD /d {start} /f'

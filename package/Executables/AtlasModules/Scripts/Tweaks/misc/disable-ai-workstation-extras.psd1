@{
    Name        = 'Disable Services an AI Workstation Does Not Use'
    # Custom build for a PC that runs AI natively on Windows with an NVIDIA GPU (no WSL2, Docker
    # or Hyper-V). Windows defaults are in %windir%\AtlasModules\Other\winServices.reg.
    Description = 'Disables resident services that local GPU AI work does not use: notifications, clipboard history, connected devices, sync, diagnostics, link tracking, data usage, Xbox, IPv6 transition, sensors, smart cards, scanners, Windows AI Fabric, biometrics and other unused services. Also stops the hypervisor from loading, so WSL2, Docker Desktop, Hyper-V and Windows Sandbox stop working.'
    Services    = @(
        # Notifications
        @{ Name = 'WpnService'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'WpnUserService'; StartupType = 4; IgnoreErrors = $true }
        # Clipboard history and cross-device clipboard (Win+V)
        @{ Name = 'cbdhsvc'; StartupType = 4; IgnoreErrors = $true }
        # Connected devices platform (nearby sharing, cross-device experiences)
        @{ Name = 'CDPUserSvc'; StartupType = 4; IgnoreErrors = $true }
        # Mail, calendar and contacts sync
        @{ Name = 'OneSyncSvc'; StartupType = 4; IgnoreErrors = $true }
        # Diagnostic policy and troubleshooters
        @{ Name = 'DPS'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'WdiServiceHost'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'WdiSystemHost'; StartupType = 4; IgnoreErrors = $true }
        # Distributed link tracking
        @{ Name = 'TrkWks'; StartupType = 4; IgnoreErrors = $true }
        # Data usage
        @{ Name = 'DusmSvc'; StartupType = 4; IgnoreErrors = $true }
        # Xbox
        @{ Name = 'XblAuthManager'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'XblGameSave'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'XboxNetApiSvc'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'XboxGipSvc'; StartupType = 4; IgnoreErrors = $true }
        # IPv6 transition technologies (Teredo, 6to4, IP-HTTPS)
        @{ Name = 'iphlpsvc'; StartupType = 4; IgnoreErrors = $true }
        # Network Connectivity Assistant (DirectAccess): it needs IP Helper and would fail at every start
        @{ Name = 'NcaSvc'; StartupType = 4; IgnoreErrors = $true }
        # Sensors (rotation, ambient light, presence)
        @{ Name = 'SensorService'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'SensrSvc'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'SensorDataService'; StartupType = 4; IgnoreErrors = $true }
        # Smart cards
        @{ Name = 'SCardSvr'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'ScDeviceEnum'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'CertPropSvc'; StartupType = 4; IgnoreErrors = $true }
        # Scanners and cameras through WIA
        @{ Name = 'stisvc'; StartupType = 4; IgnoreErrors = $true }
        # Windows AI Fabric (Windows' own on-device AI features; CUDA doesn't use it)
        @{ Name = 'WSAIFabricSvc'; StartupType = 4; IgnoreErrors = $true }
        # Windows Hello biometrics (PIN and password keep working)
        @{ Name = 'WbioSrvc'; StartupType = 4; IgnoreErrors = $true }
        # Retail demo, Insider, payments/NFC, wallet and phone
        @{ Name = 'RetailDemo'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'wisvc'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'SEMgrSvc'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'WalletService'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'PhoneSvc'; StartupType = 4; IgnoreErrors = $true }
    )
    # Native Windows AI needs no hypervisor. 'bcdedit /set hypervisorlaunchtype auto' restores it.
    Run         = @(
        @{ Exe = '{windir}\System32\bcdedit.exe'; Args = @('/set', 'hypervisorlaunchtype', 'off'); IgnoreErrors = $true }
    )
}

@{
    Name        = 'Disable Windows Features the AI Suite Replaces'
    # Custom build: only services whose job the local AI suite does are disabled; everything
    # else stays as Atlas sets it. Windows defaults are in
    # %windir%\AtlasModules\Other\winServices.reg.
    Description = 'Disables the Windows services the local AI suite replaces: notifications (the AI tools show their own), clipboard history (the AI clipboard history, Ctrl+Alt+V), troubleshooters and problem diagnostics (the AI diagnosis) and Windows'' own AI features (the local AI on the GPU).'
    Services    = @(
        # Notifications: ainotify shows the AI tools' notifications
        @{ Name = 'WpnService'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'WpnUserService'; StartupType = 4; IgnoreErrors = $true }
        # Clipboard history (Win+V): aitext's clipboard history (Ctrl+Alt+V)
        @{ Name = 'cbdhsvc'; StartupType = 4; IgnoreErrors = $true }
        # Troubleshooters and diagnostics: aidiag
        @{ Name = 'DPS'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'WdiServiceHost'; StartupType = 4; IgnoreErrors = $true }
        @{ Name = 'WdiSystemHost'; StartupType = 4; IgnoreErrors = $true }
        # Windows AI Fabric (Copilot+ PC features): the local AI suite
        @{ Name = 'WSAIFabricSvc'; StartupType = 4; IgnoreErrors = $true }
    )
}

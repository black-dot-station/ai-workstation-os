# Companion of apply-ai-keep-plan.psd1. Reads %ProgramData%\AtlasAI\plan.json, written by the
# AI setup before the install, and undoes this build's own cuts for the features kept there.
# Anything in the plan that this build doesn't turn off is ignored with a warning, so the plan
# can only bring the PC closer to how Atlas and Windows ship.
$ErrorActionPreference = 'Stop'

$planPath = Join-Path -Path $env:ProgramData -ChildPath 'AtlasAI\plan.json'
if (-not (Test-Path -LiteralPath $planPath -PathType Leaf)) {
    Write-AtlasLog -Message "AI keep plan: none at '$planPath'; every cut stays."
    return
}
$plan = [IO.File]::ReadAllText($planPath, [Text.Encoding]::UTF8) | ConvertFrom-Json
if ([int]$plan.version -ne 1 -or $null -eq $plan.keep) {
    Write-AtlasLog -Level Warning -Message "AI keep plan: '$planPath' isn't a version 1 plan; every cut stays."
    return
}
Write-AtlasLog -Message "AI keep plan: features to keep: $(@($plan.features) -join ', ')."

# What this build cuts, read from the cut definitions themselves.
$here = $PSScriptRoot
$memory = Import-AtlasDataFile -LiteralPath (Join-Path $here 'apply-memory-reduction.psd1')
$extras = Import-AtlasDataFile -LiteralPath (Join-Path $here 'disable-ai-workstation-extras.psd1')
$cutToggles = @($memory['Toggle'] | ForEach-Object { [string]$_['Name'] })
$cutServices = @($extras['Services'] | ForEach-Object { [string]$_['Name'] })

# Toggles: back to the state whose launcher Atlas marks (default).
foreach ($name in @($plan.keep.toggles)) {
    $name = [string]$name
    if ($cutToggles -cnotcontains $name) {
        Write-AtlasLog -Level Warning -Message "AI keep plan: toggle '$name' isn't one this build turns off; ignored."
        continue
    }
    try {
        $definition = Get-AtlasToggleDefinition -Name $name
        $default = @($definition.States.Values | Where-Object { [string]$_['Launcher'] -like '*(default)*' })
        if ($default.Count -ne 1) { throw "no single (default) state" }
        Invoke-AtlasToggleMachineState -Name $name -State ([string]$default[0]['Name'])
        Write-AtlasLog -Message "AI keep plan: toggle '$name' set to '$($default[0]['Name'])'."
    }
    catch {
        Write-AtlasLog -Level Warning -Message "AI keep plan: toggle '$name' stays off: $($_.Exception.Message)" -ErrorRecord $_
    }
}

# Services: back to the start type Windows had before Atlas (Atlas's backup), or the usual
# Windows start type when the backup has none.
$windowsDefault = @{
    WpnService = 2; WpnUserService = 2; cbdhsvc = 3; CDPUserSvc = 2; OneSyncSvc = 2; DPS = 2
    WdiServiceHost = 3; WdiSystemHost = 3; TrkWks = 2; DusmSvc = 2; XblAuthManager = 3; XblGameSave = 3
    XboxNetApiSvc = 3; XboxGipSvc = 3; iphlpsvc = 2; NcaSvc = 3; SensorService = 3; SensrSvc = 3; SensorDataService = 3
    SCardSvr = 3; ScDeviceEnum = 3; CertPropSvc = 3; stisvc = 3; WSAIFabricSvc = 3; WbioSrvc = 3
    RetailDemo = 3; wisvc = 3; SEMgrSvc = 3; WalletService = 3; PhoneSvc = 3
}
$backup = @{}
$backupPath = Join-Path -Path $env:SystemRoot -ChildPath 'AtlasModules\Other\winServices.reg'
if (Test-Path -LiteralPath $backupPath -PathType Leaf) {
    $current = $null
    foreach ($line in [IO.File]::ReadAllLines($backupPath)) {
        if ($line -match '^\[HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Services\\([^\]\\]+)\]$') { $current = $Matches[1]; continue }
        if ($current -and $line -match '^"Start"=dword:([0-9a-fA-F]{8})$') { $backup[$current] = [Convert]::ToInt32($Matches[1], 16) }
    }
}
foreach ($name in @($plan.keep.services)) {
    $name = [string]$name
    if ($cutServices -cnotcontains $name) {
        Write-AtlasLog -Level Warning -Message "AI keep plan: service '$name' isn't one this build disables; ignored."
        continue
    }
    $start = if ($backup.ContainsKey($name) -and $backup[$name] -in 2, 3) { $backup[$name] } elseif ($windowsDefault.ContainsKey($name)) { $windowsDefault[$name] } else { 3 }
    Invoke-AtlasServiceEntries -Entries @(@{ Name = $name; StartupType = $start; AllowMissing = $true; IgnoreErrors = $true })
    Write-AtlasLog -Message "AI keep plan: service '$name' start type $start."
}

# The hypervisor, for WSL2, Docker Desktop, Hyper-V and Windows Sandbox.
if ($plan.keep.hypervisor -eq $true) {
    & (Join-Path ([Environment]::SystemDirectory) 'bcdedit.exe') /set hypervisorlaunchtype auto | Out-Null
    if ($LASTEXITCODE -eq 0) { Write-AtlasLog -Message 'AI keep plan: the hypervisor loads at start again.' }
    else { Write-AtlasLog -Level Warning -Message "AI keep plan: bcdedit exited with $LASTEXITCODE; the hypervisor stays off." }
}

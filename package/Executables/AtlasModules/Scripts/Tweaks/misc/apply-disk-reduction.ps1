# Companion of apply-disk-reduction.psd1. Every step is best effort: a failure is logged
# as a warning and the rest still run, so the install is never stopped by a disk cleanup.
$ErrorActionPreference = 'Stop'

function Invoke-DiskStep {
    param([string]$Label, [scriptblock]$Action)
    try {
        & $Action
        Write-AtlasLog -Message "Disk reduction: $Label done."
    }
    catch {
        Write-AtlasLog -Level Warning -Message "Disk reduction: $Label failed: $($_.Exception.Message)" -ErrorRecord $_
    }
}

function Invoke-Native {
    param([string]$FilePath, [string[]]$ArgumentList, [int[]]$AllowedExitCodes = @(0))
    & $FilePath @ArgumentList | Out-Null
    if ($AllowedExitCodes -notcontains $LASTEXITCODE) {
        throw "$([IO.Path]::GetFileName($FilePath)) exited with code $LASTEXITCODE."
    }
}

$system32 = [Environment]::SystemDirectory

# Capabilities the AI setup chose to keep before the install (%ProgramData%\AtlasAI\plan.json,
# see apply-ai-keep-plan). 'Recall' there keeps Recall.
$keptCapabilities = @()
$planPath = Join-Path -Path $env:ProgramData -ChildPath 'AtlasAI\plan.json'
if (Test-Path -LiteralPath $planPath -PathType Leaf) {
    try {
        $plan = [IO.File]::ReadAllText($planPath, [Text.Encoding]::UTF8) | ConvertFrom-Json
        if ([int]$plan.version -eq 1) { $keptCapabilities = @($plan.keep.capabilities | ForEach-Object { [string]$_ }) }
    }
    catch {
        Write-AtlasLog -Level Warning -Message "Disk reduction: the AI keep plan can't be read, so every capability goes: $($_.Exception.Message)"
    }
}

# 1. Windows Search index. Indexing is disabled by apply-memory-reduction, which stops
#    WSearch but leaves Windows.edb behind; aisearch keeps its own small index instead.
Invoke-DiskStep -Label 'removing the Windows Search index' -Action {
    $service = Get-Service -Name WSearch -ErrorAction SilentlyContinue
    if ($service -and $service.Status -ne 'Stopped') { Stop-Service -Name WSearch -Force -ErrorAction Stop }
    $programData = [Environment]::GetFolderPath([Environment+SpecialFolder]::CommonApplicationData)
    $data = Join-Path -Path $programData -ChildPath 'Microsoft\Search\Data\Applications\Windows'
    if (Test-Path -LiteralPath $data) { Remove-Item -LiteralPath $data -Recurse -Force -ErrorAction Stop }
}

# 2. Windows capabilities this PC doesn't use. Speech is replaced by nothing on purpose
#    (no voice input or Narrator voices); face sign-in can't work with WbioSrvc disabled,
#    and scanning can't work with stisvc disabled. Windows OCR goes too: the AI suite reads
#    text on screen with its own model (Ctrl+Alt+S), so the Snipping Tool's text actions
#    stop working. The IME stays.
$capabilityPrefixes = @(
    'Language.Speech~~~', 'Language.TextToSpeech~~~', 'Language.Handwriting~~~', 'Language.OCR~~~',
    'Hello.Face.', 'MathRecognizer~~~~', 'Browser.InternetExplorer~~~~',
    'Media.WindowsMediaPlayer~~~~', 'Print.Fax.Scan~~~~'
)
foreach ($kept in @($capabilityPrefixes | Where-Object { $keptCapabilities -contains $_ })) {
    Write-AtlasLog -Message "Disk reduction: keeping $kept (AI keep plan)."
}
$capabilityPrefixes = @($capabilityPrefixes | Where-Object { $keptCapabilities -notcontains $_ })
Invoke-DiskStep -Label 'removing unused Windows capabilities' -Action {
    $installed = @(Dism\Get-WindowsCapability -Online -ErrorAction Stop | Where-Object {
            $name = [string]$_.Name
            [string]$_.State -eq 'Installed' -and @($capabilityPrefixes | Where-Object { $name.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0
        })
    foreach ($capability in $installed) {
        try {
            Invoke-Native -FilePath (Join-Path $system32 'dism.exe') `
                -ArgumentList @('/Online', '/Remove-Capability', "/CapabilityName:$($capability.Name)", '/NoRestart', '/Quiet') `
                -AllowedExitCodes @(0, 3010)
            Write-AtlasLog -Message "Disk reduction: removed capability $($capability.Name)."
        }
        catch {
            Write-AtlasLog -Level Warning -Message "Disk reduction: capability $($capability.Name) stays: $($_.Exception.Message)" -ErrorRecord $_
        }
    }
}

# 2b. Recall's files (Copilot+ PCs only). Atlas's policies already keep it off; the AI
#     suite's chat answers about the screen only when asked, and keeps nothing.
Invoke-DiskStep -Label 'removing Recall' -Action {
    if ($keptCapabilities -contains 'Recall') {
        Write-AtlasLog -Message 'Disk reduction: keeping Recall (AI keep plan).'
        return
    }
    $recall = Dism\Get-WindowsOptionalFeature -Online -FeatureName Recall -ErrorAction SilentlyContinue
    if ($recall -and [string]$recall.State -notin @('DisabledWithPayloadRemoved')) {
        Invoke-Native -FilePath (Join-Path $system32 'dism.exe') `
            -ArgumentList @('/Online', '/Disable-Feature', '/FeatureName:Recall', '/Remove', '/NoRestart', '/Quiet') `
            -AllowedExitCodes @(0, 3010)
        Write-AtlasLog -Message 'Disk reduction: removed Recall.'
    }
}

# 3. Superseded components in WinSxS. /ResetBase makes installed updates permanent.
#    It can't run now: the removals above (and Atlas's own DISM work) leave operations
#    pending until the restart, and DISM refuses with 0x800F0806. A one-time task runs it
#    as SYSTEM shortly after the next start, writes its result to Atlas's log folder, and
#    removes itself.
Invoke-DiskStep -Label 'scheduling the component store cleanup after the restart' -Action {
    $taskName = 'AtlasOS-ResetBaseAfterRestart'
    $logFolder = Join-Path -Path $env:SystemRoot -ChildPath 'AtlasModules\Logs\install'
    $logFile = Join-Path -Path $logFolder -ChildPath 'reset-base-after-restart.log'
    $dism = Join-Path $system32 'dism.exe'
    $command = "`"$dism`" /Online /Cleanup-Image /StartComponentCleanup /ResetBase /Quiet > `"$logFile`" 2>&1 & " +
        "echo exit code !ERRORLEVEL! >> `"$logFile`" & " +
        "`"$(Join-Path $system32 'schtasks.exe')`" /Delete /TN $taskName /F"
    # /v:on: !ERRORLEVEL! is read after dism, not before. The outer quotes are for cmd /c,
    # which strips the first and last quote of the line: without them the paths break apart.
    $action = New-ScheduledTaskAction -Execute (Join-Path $system32 'cmd.exe') -Argument "/v:on /c `"$command`""
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $trigger.Delay = 'PT3M'   # after start-up work settles
    $principal = New-ScheduledTaskPrincipal -UserId 'S-1-5-18' -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 3) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Force -ErrorAction Stop | Out-Null
}

# 4. CompactOS: Windows binaries are decompressed on read, which costs little CPU on a
#    modern PC and frees a few GB.
Invoke-DiskStep -Label 'compressing Windows files (CompactOS)' -Action {
    Invoke-Native -FilePath (Join-Path $system32 'compact.exe') -ArgumentList @('/CompactOS:always')
}

<#
.SYNOPSIS
    Stops the suite and removes its scheduled tasks. With -RemoveData, also deletes the
    search index, settings, notification history, logs, translations and the Python environment.
    uv, Ollama and its models are left in place.
#>
param([switch]$RemoveData)

. (Join-Path $PSScriptRoot 'common.ps1')

Write-Step (T 'Stopping')
foreach ($task in $Tasks) {
    Stop-ScheduledTask -TaskPath $TaskPath -TaskName $task.Name -ErrorAction SilentlyContinue
}
foreach ($p in Get-SuiteProcesses) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
Write-Ok (T 'Stopped')

Write-Step (T 'Removing the tasks')
foreach ($task in $Tasks) {
    if (Get-ScheduledTask -TaskPath $TaskPath -TaskName $task.Name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskPath $TaskPath -TaskName $task.Name -Confirm:$false
        Write-Ok $task.Label
    }
}

foreach ($path in @($Shortcuts) + @($OldShortcuts)) {
    if (Test-Path $path) { Remove-Item -Force $path; Write-Ok (T 'Removed: {path}' @{ path = $path }) }
}
if ((Test-Path $StartMenuDir) -and -not (Get-ChildItem -Force $StartMenuDir)) { Remove-Item -Force $StartMenuDir }
Remove-ItemProperty -Path $RunOnceKey -Name $RunOnceName -ErrorAction SilentlyContinue
foreach ($menu in $Menus) { [Microsoft.Win32.Registry]::CurrentUser.DeleteSubKeyTree($menu.Key, $false) }
if (Set-UserPathEntry $BinDir $false) { Send-EnvironmentChange }

if ($RemoveData) {
    Write-Step (T 'Removing the data')
    $targets = @(
        (Join-Path $env:APPDATA 'aisearch'),
        (Join-Path $env:APPDATA 'ainotify'),
        (Join-Path $env:LOCALAPPDATA 'aisuite'),
        (Join-Path $SuiteRoot 'lang'),
        (Join-Path $SuiteRoot '.venv')
    )
    foreach ($t in $targets) { if (Test-Path $t) { Write-Host "  $t" } }
    if (Confirm-Choice (T 'The folders above are deleted. This cannot be undone. Go ahead?') $false) {
        foreach ($t in $targets) { if (Test-Path $t) { Remove-Item -Recurse -Force $t; Write-Ok (T 'Removed: {path}' @{ path = $t }) } }
    }
}
Write-Host ''
Write-Host (T 'Uninstalled. uv, Ollama and the models stay (ollama rm <model> removes a model).')

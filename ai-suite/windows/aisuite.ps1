<#
.SYNOPSIS
    Start, stop and inspect the local AI suite.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File windows\aisuite.ps1 status
#>
param(
    [ValidateSet('status', 'start', 'stop', 'restart', 'logs')]
    [string]$Action = 'status',
    [string]$Log      # with 'logs': notify | search | text | index | diag
)

. (Join-Path $PSScriptRoot 'common.ps1')

function Stop-Suite {
    foreach ($task in $Tasks) {
        Stop-ScheduledTask -TaskPath $TaskPath -TaskName $task.Name -ErrorAction SilentlyContinue
    }
    $procs = Get-SuiteProcesses
    foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    Write-Ok (T 'Stopped ({count} processes)' @{ count = $procs.Count })
}

function Start-Suite {
    foreach ($task in Get-SuiteTasks | Where-Object { $_.Trigger -eq 'logon' }) {
        Start-ScheduledTask -TaskPath $TaskPath -TaskName $task.Name
    }
    Write-Ok (T 'Started the resident tools.')
}

function Test-Endpoint([string]$Url) {
    try { Invoke-RestMethod -Uri $Url -TimeoutSec 3 | Out-Null; return $true } catch { return $false }
}

function Format-TaskResult([long]$Code) {
    switch ($Code) {
        0 { T 'succeeded' }
        0x41301 { T 'running' }
        0x41303 { T 'not run yet' }
        0x41306 { T 'ended by the user' }
        default { '0x{0:X}' -f $Code }
    }
}

switch ($Action) {
    'stop' { Stop-Suite }
    'start' { Start-Suite }
    'restart' { Stop-Suite; Start-Sleep -Seconds 1; Start-Suite }
    'logs' {
        if ($Log) {
            $file = Join-Path $LogDir "$Log.log"
            if (Test-Path $file) { Get-Content $file -Tail 60 -Encoding UTF8 } else { Write-Warn (T '{path} does not exist.' @{ path = $file }) }
        } else {
            Get-ChildItem $LogDir -Filter *.log -ErrorAction SilentlyContinue |
                Select-Object Name, Length, LastWriteTime | Format-Table -AutoSize
            Write-Host (T 'To show one: aisuite.ps1 logs -Log search')
        }
    }
    'status' {
        Write-Step (T 'Tasks')
        foreach ($task in Get-SuiteTasks) {
            $t = Get-ScheduledTask -TaskPath $TaskPath -TaskName $task.Name -ErrorAction SilentlyContinue
            if ($t) {
                $info = $t | Get-ScheduledTaskInfo
                $last = if ($info.LastRunTime -and $info.LastRunTime.Year -gt 2000) { $info.LastRunTime.ToString('MM/dd HH:mm') } else { '-' }
                '{0,-8} {1,-8} {2} {3,-11} {4} {5,-10} {6}' -f $task.Name, $t.State, (T 'last'), $last, (T 'result'), (Format-TaskResult $info.LastTaskResult), $task.Label
            } else {
                '{0,-8} {1,-8} {2}' -f $task.Name, (T 'missing'), $task.Label
            }
        }
        Write-Step (T 'Processes')
        $procs = Get-SuiteProcesses
        # One line per tool: the stub and the real Python together.
        $groups = $procs | Group-Object { if ($_.CommandLine -match 'launch\.pyw"?\s+(\S+)') { $Matches[1] } else { T 'other' } }
        foreach ($g in $groups) {
            $mb = ($g.Group | ForEach-Object { (Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue).WorkingSet64 } |
                Measure-Object -Sum).Sum / 1MB
            '{0,-8} {1,5} MB   pid {2}' -f $g.Name, [math]::Round($mb), (($g.Group | ForEach-Object ProcessId) -join ', ')
        }
        if (-not $procs) { Write-Warn (T 'Not running. aisuite.ps1 start starts them.') }
        Write-Step (T 'Connections')
        $noAnswer = T 'no answer'
        '{0,-22} {1}' -f (T 'Notification server'), $(if (Test-Endpoint 'http://127.0.0.1:8766/ping') { 'OK' } else { $noAnswer })
        '{0,-22} {1}' -f (T 'Search server'), $(if (Test-Endpoint 'http://127.0.0.1:8765/status') { 'OK' } else { $noAnswer })
        $llmUrl = Get-LlmUrl
        $probe = if ((Get-LlmApi) -eq 'openai') { "$llmUrl/v1/models" } else { "$llmUrl/api/tags" }
        '{0,-22} {1}' -f "AI ($llmUrl)", $(if (Test-Endpoint $probe) { 'OK' } else { $noAnswer })
        $ollama = Get-Command ollama -ErrorAction SilentlyContinue
        if ($ollama -and (Test-LocalUrl $llmUrl)) {
            Write-Step (T 'Models loaded in Ollama (empty: memory is free)')
            & ollama ps
        }
    }
}

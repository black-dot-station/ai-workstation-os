<#
.SYNOPSIS
    Installs the local AI suite (aisearch, aidiag, aitext, ainotify, aisetup), Ollama and the
    models, and starts the suite at sign-in.
.DESCRIPTION
    The AI is required: this build of Atlas turns off Windows features that the suite
    replaces, and the Atlas package refuses to install until the AI is ready. So every step
    here either succeeds or stops the setup with an error; nothing is skipped.

    Normally start.ps1 (Start-Here.cmd) runs this before Atlas. To run it by hand, as the
    user who will use the PC:
        powershell -ExecutionPolicy Bypass -File windows\setup.ps1
    It is safe to run again: each step skips what is already done.

    The AI runs in Ollama on this PC's NVIDIA GPU. To use Ollama on another PC instead, set
    the user environment variable AISUITE_LLM_URL (e.g. http://192.168.1.20:11434) first;
    that PC then needs both models.
#>
param(
    [string]$Model = 'bonsai-2:27b', # LLM for aidiag, aitext and aisetup (8.3 GB)
    [string]$EmbedModel = 'bge-m3',  # embedding model for aisearch (1.2 GB)
    [switch]$Unattended,             # no questions: every answer is yes (start.ps1 uses this)
    [switch]$NoTasks,                # don't register the scheduled tasks
    [switch]$NoStart                 # register the tasks but don't start them now
)

. (Join-Path $PSScriptRoot 'common.ps1')
Set-Location $SuiteRoot
Write-Host (T 'AI suite setup: {path}' @{ path = $SuiteRoot }) -ForegroundColor White

function Stop-Setup([string]$Message) {
    Write-Host "  XX  $Message" -ForegroundColor Red
    Write-Host (T 'The setup stopped. Fix the problem above and run it again; finished steps are skipped.') -ForegroundColor Red
    exit 1
}

function Ask([string]$Question) { if ($Unattended) { return $true } return Confirm-Choice $Question }

$registered = @{}
function Register-SuiteTask($Task) {
    <# Registers one of the suite's tasks (common.ps1 $Tasks) for this user. #>
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name   # USERDOMAIN can be wrong (e.g. over SSH)
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
    $argument = ("`"$Launcher`" $($Task.Name) $($Task.Module) $($Task.Args)").TrimEnd()
    $action = New-ScheduledTaskAction -Execute $PythonW -Argument $argument -WorkingDirectory $SuiteRoot
    switch ($Task.Trigger) {
        'logon' { $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user }
        'daily' { $trigger = New-ScheduledTaskTrigger -Daily -At '03:00' }
        'hourly' {
            $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) `
                -RepetitionInterval (New-TimeSpan -Hours 1)
        }
    }
    try {
        Register-ScheduledTask -TaskPath $TaskPath -TaskName $Task.Name -Action $action -Trigger $trigger `
            -Principal $principal -Settings $settings -Description "aisuite: $($Task.Label)" -Force | Out-Null
        $registered[$Task.Name] = $true
        Write-Ok $Task.Label
    } catch {
        Stop-Setup (T '{task} could not be registered: {error}' @{ task = $Task.Label; error = $_.Exception.Message })
    }
}

$package = Get-AppPackageName
if ($package) {
    Stop-Setup (T 'This window runs inside an app ({app}), where Windows keeps the files the setup writes away from everything else. Run the setup from File Explorer or a PowerShell window instead.' @{ app = $package })
}
if ($SuiteRoot -match '\s') {
    Stop-Setup (T 'The folder path contains a space. Move the folder somewhere without spaces (e.g. C:\aisuite) and run it again.')
}

# ---------------------------------------------------------------------------
Write-Step (T '1/7 NVIDIA GPU')
# AISUITE_LLM_URL pointing at another PC: the AI runs there, and this PC needs no GPU or Ollama.
$LlmUrl = Get-LlmUrl
$RemoteLlm = -not (Test-LocalUrl $LlmUrl)
$smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if ($smi) {
    $gpu = & nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader
    Write-Ok "$gpu"
} elseif ($RemoteLlm) {
    Write-Ok (T 'The AI runs on another PC ({url}, AISUITE_LLM_URL); this PC''s GPU isn''t used.' @{ url = $LlmUrl })
} else {
    Stop-Setup (T 'nvidia-smi was not found. Install the NVIDIA driver first: the AI runs on the GPU, and on the CPU it would be far too slow.')
}

# ---------------------------------------------------------------------------
Write-Step (T '2/7 uv (Python and packages)')
$uv = Find-Uv
if (-not $uv) {
    Write-Host ('  ' + (T 'uv is not installed. It is installed with the official installer (https://astral.sh/uv/install.ps1).'))
    if (-not (Ask (T 'Install uv?'))) { Stop-Setup (T 'uv is required.') }
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    $uv = Find-Uv
    if (-not $uv) { Stop-Setup (T 'uv is still missing after installing it. Run this again in a new PowerShell window.') }
}
Write-Ok (& $uv --version)

# ---------------------------------------------------------------------------
Write-Step (T '3/7 Python and packages')
Write-Host ('  ' + (T 'Downloading Python and the packages. This takes a few minutes, and the window may show nothing for a while.'))
if ((Invoke-Quiet $uv @('python', 'install', '3.12')) -ne 0) { Stop-Setup (T 'Python 3.12 could not be installed.') }
$syncArgs = @('sync', '--all-packages', '--extra', 'docs')
if (Test-Path (Join-Path $SuiteRoot 'uv.lock')) { $syncArgs += '--locked' }
if ((Invoke-Quiet $uv $syncArgs) -ne 0) { Stop-Setup (T 'The packages could not be installed. Check the error above.') }
# python.exe, not pythonw.exe: PowerShell doesn't wait for a windowed program's exit code.
$tk = & $uv run --no-sync python -c "import tkinter; print('tk-ok')"
if ($tk -ne 'tk-ok') { Stop-Setup (T 'tkinter is missing, so the hotkey and notification windows can''t open.') }

# ---------------------------------------------------------------------------
Write-Step (T '4/7 Ollama (runs every AI model: text {model}, search {embed})' @{ model = $Model; embed = $EmbedModel })
if ((Get-LlmApi) -ne 'ollama') {
    Stop-Setup (T 'AISUITE_API is set to {api}. This build needs Ollama; remove AISUITE_API and run this again.' @{ api = (Get-LlmApi) })
}
if (-not $RemoteLlm) {
    $ollamaExe = Get-OllamaExe
    $installedNow = -not $ollamaExe
    if (-not $ollamaExe) {
        Write-Host ('  ' + (T 'Ollama is not installed. It is installed now (winget, or the installer from ollama.com).'))
        if (-not (Ask (T 'Install Ollama?'))) { Stop-Setup (T 'Ollama is required.') }
        Write-Host ('  ' + (T 'Downloading and installing Ollama (about 2 GB). This takes a few minutes, and the window may show nothing for a while.'))
        $winget = Get-Command winget -ErrorAction SilentlyContinue
        if ($winget) {
            $null = Invoke-Quiet $winget.Source @('install', '--id', 'Ollama.Ollama', '-e', '--silent',
                '--accept-package-agreements', '--accept-source-agreements')
        }
        $ollamaExe = Get-OllamaExe
        if (-not $ollamaExe) {
            $installer = Join-Path $env:TEMP 'OllamaSetup.exe'
            $curl = Get-Command curl.exe -ErrorAction SilentlyContinue   # shows its progress; in Windows since 2018
            if ($curl) {
                $null = Invoke-Quiet $curl.Source @('-L', '--fail', '-o', "`"$installer`"", 'https://ollama.com/download/OllamaSetup.exe')
            } else {
                $ProgressPreference = 'SilentlyContinue'   # Windows PowerShell's progress bar makes the download far slower
                Invoke-WebRequest -Uri 'https://ollama.com/download/OllamaSetup.exe' -OutFile $installer -UseBasicParsing
            }
            Wait-QuietProcess (Start-Process -FilePath $installer -ArgumentList '/VERYSILENT', '/NORESTART', '/SUPPRESSMSGBOXES' -PassThru)
            Remove-Item $installer -ErrorAction SilentlyContinue
            $ollamaExe = Get-OllamaExe
        }
        if (-not $ollamaExe) { Stop-Setup (T 'Ollama could not be installed. Install it from https://ollama.com/download and run this again.') }
    }
    Write-Ok "Ollama: $ollamaExe"
    # The installer opens Ollama's app with its chat window. This build runs the server without
    # a window instead (the \aisuite\ollama task), so the app is closed and kept from starting
    # at sign-in.
    # Its server goes with it: the server is the \aisuite\ollama task's from now on.
    if ($installedNow) { Write-Host ('  ' + (T 'Closing Ollama''s app; this build runs Ollama without a window…')) }
    Stop-OllamaApp -WaitSeconds $(if ($installedNow) { 10 } else { 0 })
    if ($null -eq (Get-OllamaModels $LlmUrl)) {
        Write-Host ('  ' + (T 'Starting the Ollama server…'))
        if ($NoTasks) {
            Start-Process -FilePath $ollamaExe -ArgumentList 'serve' -WindowStyle Hidden
        } else {
            Register-SuiteTask ($Tasks | Where-Object { $_.Name -eq 'ollama' })
            Start-ScheduledTask -TaskPath $TaskPath -TaskName 'ollama'
        }
        for ($i = 0; $i -lt 30 -and $null -eq (Get-OllamaModels $LlmUrl); $i++) { Start-Sleep -Seconds 1 }
    }
}
$have = Get-OllamaModels $LlmUrl
if ($null -eq $have) { Stop-Setup (T 'Ollama at {url} doesn''t answer. Start Ollama and run this again.' @{ url = $LlmUrl }) }
foreach ($m in @($Model, $EmbedModel)) {
    if (Test-ModelPresent $have $m) { Write-Ok (T '{model} is ready' @{ model = $m }); continue }
    if ($RemoteLlm) { Stop-Setup (T '{url} doesn''t have {model}. Run "ollama pull {model}" on that PC.' @{ url = $LlmUrl; model = $m }) }
    Write-Host ('  ' + (T 'Downloading {model}…' @{ model = $m }))
    & $ollamaExe pull $m
    if ($LASTEXITCODE -ne 0 -or -not (Test-ModelPresent (Get-OllamaModels $LlmUrl) $m)) {
        Stop-Setup (T '{model} could not be downloaded. Check the connection and run this again.' @{ model = $m })
    }
    Write-Ok (T '{model} is ready' @{ model = $m })
}
# One setting for every tool that uses the LLM (aidiag, aitext, aisetup).
[Environment]::SetEnvironmentVariable('AISUITE_MODEL', $Model, 'User')
$env:AISUITE_MODEL = $Model
Write-Ok (T 'The text AI is {model} (user environment variable AISUITE_MODEL)' @{ model = $Model })

# ---------------------------------------------------------------------------
Write-Step (T '5/7 Settings')
$searchConfig = Join-Path $env:APPDATA 'aisearch\config.toml'
if (-not (Test-Path $searchConfig)) {
    & $uv run --no-sync aisearch init | Out-Null
    if ($EmbedModel -ne 'bge-m3') {
        (Get-Content $searchConfig -Raw -Encoding UTF8) -replace "(?m)^model = .*$", "model = '$EmbedModel'" |
            Set-Content $searchConfig -Encoding UTF8 -NoNewline
    }
    Write-Ok (T 'Created the search settings: {path}' @{ path = $searchConfig })
    Write-Host ('  ' + (T 'By default it searches Documents, Desktop and Downloads. Edit roots to change that.'))
} else {
    Write-Ok (T 'The search settings exist: {path}' @{ path = $searchConfig })
}
# Messages in this PC's language: languages without a shipped translation are translated once
# by the AI that was just set up.
& $uv run --no-sync python -m ailang generate
if ($LASTEXITCODE -ne 0) { Write-Warn (T 'The messages could not be translated into this PC''s language; English is shown instead.') }
$script:SuiteMessages = $null   # read the new translation from here on

# ---------------------------------------------------------------------------
Write-Step (T '6/7 Start at sign-in (Task Scheduler)')
if ($NoTasks) {
    Write-Warn (T '-NoTasks was given, so no tasks are registered.')
} else {
    foreach ($task in Get-SuiteTasks) {
        # Registered already in 4/7, or its server is running: left as it is, because registering
        # a running task again restarts it.
        $running = $task.Name -eq 'ollama' -and
            (Get-ScheduledTask -TaskPath $TaskPath -TaskName 'ollama' -ErrorAction SilentlyContinue).State -eq 'Running'
        if ($registered[$task.Name] -or $running) { Write-Ok $task.Label; continue }
        Register-SuiteTask $task
    }
    if (-not $NoStart) {
        foreach ($task in Get-SuiteTasks | Where-Object { $_.Trigger -eq 'logon' }) {
            # A tool still running from before this setup runs the old code (Start-ScheduledTask
            # does nothing to a running task), so it is stopped first. Not the Ollama server:
            # restarting it would only unload the models.
            if ($task.Name -ne 'ollama') { Stop-SuiteTask $task.Name }
            Start-ScheduledTask -TaskPath $TaskPath -TaskName $task.Name -ErrorAction SilentlyContinue
        }
        Write-Ok (T 'Started the resident tools.')
        # The first search index now, in the background, so search finds things today and not
        # only after the nightly update.
        Start-ScheduledTask -TaskPath $TaskPath -TaskName 'index' -ErrorAction SilentlyContinue
        Write-Ok (T 'Building the first search index in the background.')
    }
}

# ---------------------------------------------------------------------------
Write-Step (T '7/7 Icons for the AI features (desktop and Start menu)')
foreach ($exe in @($AiSetupExe, $AiDiagExe, $PythonW)) {
    if (-not (Test-Path $exe)) { Stop-Setup (T '{path} is missing. Check the package install in step 3.' @{ path = $exe }) }
}
foreach ($path in $OldShortcuts) { if (Test-Path $path) { Remove-Item -Force $path } }
$null = New-Item -ItemType Directory -Force -Path $StartMenuDir
$shell = New-Object -ComObject WScript.Shell
foreach ($icon in $Icons) {
    foreach ($folder in @([Environment]::GetFolderPath('Desktop'), $StartMenuDir)) {
        $link = $shell.CreateShortcut((Join-Path $folder ($icon.Name + '.lnk')))
        $link.TargetPath = $icon.Target
        $link.Arguments = $icon.Args
        $link.WorkingDirectory = $SuiteRoot
        $link.IconLocation = (Join-Path $IconDir ($icon.Icon + '.ico')) + ',0'
        $link.Description = $icon.Info
        $link.Save()
    }
}
Write-Ok (T 'Added {n} icons to the desktop and to "AI Workstation" in the Start menu' @{ n = $Icons.Count })
# "What the AI can do" opens by itself once, at the next sign-in.
if (-not (Test-Path $RunOnceKey)) { $null = New-Item -Path $RunOnceKey }
Set-ItemProperty -Path $RunOnceKey -Name $RunOnceName -Value ('"{0}" -m aitext.cli guide' -f $PythonW)
Write-Ok (T '"What the AI can do" opens once at the next sign-in')
foreach ($menu in $Menus) {
    $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($menu.Key)
    try {
        $key.SetValue('', $menu.Text)
        $key.SetValue('Icon', (Join-Path $IconDir ($menu.Icon + '.ico')))
        $key.SetValue('MultiSelectModel', 'Single')
        $command = $key.CreateSubKey('command')
        $command.SetValue('', $menu.Command)
        $command.Close()
    } finally { $key.Close() }
}
Write-Ok (T 'Added "Summarise or ask with AI" and "Open in AI Editor" to the right-click menu')
if (Set-UserPathEntry $BinDir $true) { Send-EnvironmentChange }
Write-Ok (T 'Added the "ai" command to Command Prompt and PowerShell (in windows opened from now on)')

Write-Host ''
Write-Host (T 'The AI suite is set up.')
Write-Host ('  ' + (T 'Search          http://127.0.0.1:8765/ (or the command: uv run aisearch search <what to find>)'))
Write-Host ('  ' + (T 'Proofread       select text, Ctrl+Alt+P'))
Write-Host ('  ' + (T 'Translate       select text, Ctrl+Alt+T'))
Write-Host ('  ' + (T 'AI chat         Ctrl+Alt+C (also about the screen and your own files; in place of Copilot)'))
Write-Host ('  ' + (T 'Screen text     Ctrl+Alt+S, then drag around it (read, translate, explain)'))
Write-Host ('  ' + (T 'History         Ctrl+Alt+V (clipboard history; the AI finds things by meaning)'))
Write-Host ('  ' + (T 'Diagnosis       uv run aidiag check  /  uv run aidiag ask <symptom>'))
Write-Host ('  ' + (T 'Notifications   bottom right; uv run ainotify wrap -- <command> tells you when it ends'))
Write-Host ('  ' + (T 'AI setup        the "AI setup" icon (turn features back on by talking)'))
Write-Host ('  ' + (T 'Icons           on the desktop: What the AI can do, AI chat, Screen text, Clipboard history, AI Explorer, AI Editor, PC check, AI setup'))
Write-Host ('  ' + (T 'Command line    ai <what you want to do> (the AI writes the command); <command> | ai explains the output'))
Write-Host ('  ' + (T 'Right-click     a file or folder: Summarise or ask with AI; a script: Open in AI Editor'))
Write-Host ('  ' + (T 'Manage          powershell -File windows\aisuite.ps1 status|start|stop|logs'))
Write-Host ('  ' + (T 'Logs            {path}' @{ path = $LogDir }))
Write-Host ''
Write-Host (T 'The search index is updated every night at 3:00. To update it now: uv run aisearch index')
exit 0

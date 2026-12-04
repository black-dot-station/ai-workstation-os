# Shared by start.ps1, setup.ps1, aisuite.ps1 and uninstall.ps1. Saved as UTF-8 with BOM so
# Windows PowerShell 5.1 reads it correctly.

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
$env:PYTHONUTF8 = '1'

$SuiteRoot = Split-Path -Parent $PSScriptRoot
$TaskPath = '\aisuite\'
$PythonW = Join-Path $SuiteRoot '.venv\Scripts\pythonw.exe'
$Launcher = Join-Path $SuiteRoot 'windows\launch.pyw'
$LogDir = Join-Path $env:LOCALAPPDATA 'aisuite\logs'
$AiSetupExe = Join-Path $SuiteRoot '.venv\Scripts\aisetup.exe'
$DefaultModel = 'bonsai-2:27b'   # LLM for aidiag, aitext and aisetup
$DefaultEmbedModel = 'bge-m3'    # embedding model for aisearch
# What start.ps1 leaves for the Atlas package: proof that the AI is ready (the package won't
# install without it).
$AtlasAiDir = Join-Path $env:ProgramData 'AtlasAI'

# ---------------------------------------------------------------------------
# Messages in the Windows display language. The scripts are written in English; a translation
# comes from windows\locales\<language>.json (shipped) or lang\windows.<language>.json (made
# by the local AI during setup, see ailang). Anything without a translation stays English.
function Get-SuiteLanguage {
    if ($env:AISUITE_LANG) { return $env:AISUITE_LANG }
    # Not CurrentUICulture: Windows PowerShell's console host switches it to en-US when the
    # console uses UTF-8 (code page 65001, which these scripts set). The display language is
    # what the user chose in Settings, else the language Windows was installed in.
    $desktop = 'HKCU:\Control Panel\Desktop'
    foreach ($place in @(@($desktop, 'PreferredUILanguages'), @("$desktop\MuiCached", 'MachinePreferredUILanguages'))) {
        $value = (Get-ItemProperty -LiteralPath $place[0] -Name $place[1] -ErrorAction SilentlyContinue).($place[1])
        $first = @($value | Where-Object { $_ }) | Select-Object -First 1
        if ($first) { return [string]$first }
    }
    $installed = [Globalization.CultureInfo]::InstalledUICulture.Name
    if ($installed) { return $installed }
    return [Globalization.CultureInfo]::CurrentUICulture.Name
}

function Get-LanguageCandidates([string]$Tag) {
    # Most specific first, as ailang.candidates: zh-TW -> zh-TW, zh-Hant, zh.
    $chinese = @{ 'zh-tw' = 'zh-Hant'; 'zh-hk' = 'zh-Hant'; 'zh-mo' = 'zh-Hant'; 'zh-cn' = 'zh-Hans'; 'zh-sg' = 'zh-Hans' }
    $parts = @($Tag -split '[-_]' | Where-Object { $_ })
    $out = New-Object Collections.Generic.List[string]
    for ($n = $parts.Count; $n -ge 1; $n--) {
        if ($n -eq 1 -and $chinese.ContainsKey($Tag.ToLower())) { $out.Add($chinese[$Tag.ToLower()]) }
        $out.Add(($parts[0..($n - 1)] -join '-'))
    }
    return @($out | Select-Object -Unique)
}

function New-MessageTable { return , (New-Object 'Collections.Generic.Dictionary[string,string]') }

function Read-JsonTable([string]$Path) {
    <# A catalog as a case-sensitive table ("Stopped" and "stopped" are different messages).
       Windows PowerShell's ConvertFrom-Json refuses keys that differ only in case, so the
       .NET serializer reads it there. #>
    $table = New-MessageTable
    if (Test-Path -LiteralPath $Path) {
        try {
            $text = [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8)
            if ($PSVersionTable.PSVersion.Major -ge 6) {
                $data = $text | ConvertFrom-Json -AsHashtable
            } else {
                Add-Type -AssemblyName System.Web.Extensions
                $serializer = New-Object Web.Script.Serialization.JavaScriptSerializer
                $serializer.MaxJsonLength = [int]::MaxValue
                $data = $serializer.DeserializeObject($text)
            }
            foreach ($k in @($data.Keys)) { if ($data[$k] -is [string]) { $table[[string]$k] = $data[$k] } }
        } catch {
            Write-Host "  !!  $Path : $($_.Exception.Message)" -ForegroundColor Yellow
        }
    }
    return , $table
}

function Read-SuiteMessages {
    $language = Get-SuiteLanguage
    if ($language -match '^en($|-)') { return , (New-MessageTable) }
    foreach ($name in Get-LanguageCandidates $language) {
        $generated = Read-JsonTable (Join-Path $SuiteRoot "lang\windows.$name.json")
        $shipped = Read-JsonTable (Join-Path $PSScriptRoot "locales\$name.json")
        if ($shipped.Count -or $generated.Count) {
            foreach ($k in $shipped.Keys) { $generated[$k] = $shipped[$k] }
            return , $generated
        }
    }
    return , (New-MessageTable)
}

$script:SuiteMessages = $null
function T([string]$Text, [hashtable]$Values) {
    <# The text in the user's language; {name} placeholders are filled from $Values. #>
    if ($null -eq $script:SuiteMessages) { $script:SuiteMessages = Read-SuiteMessages }
    $out = if ($script:SuiteMessages.ContainsKey($Text)) { $script:SuiteMessages[$Text] } else { $Text }
    if ($Values) { foreach ($k in $Values.Keys) { $out = $out.Replace("{$k}", [string]$Values[$k]) } }
    return $out
}

# ---------------------------------------------------------------------------
# The AI features as icons, on the desktop and in a Start menu folder, so people see what the
# AI does (an AI nobody finds gets removed). The chat, screen text and clipboard history open
# in the running hotkey helper (aitext open); the others are programs of their own.
$StartMenuDir = Join-Path ([Environment]::GetFolderPath('Programs')) 'AI Workstation'
$IconDir = Join-Path $PSScriptRoot 'icons'
$AiDiagExe = Join-Path $SuiteRoot '.venv\Scripts\aidiag.exe'
$Icons = @(
    @{ Name = (T 'What the AI can do'); Target = $PythonW; Args = '-m aitext.cli guide'; Icon = 'ai-guide'; Info = (T 'What each AI feature does, and how to start it') }
    @{ Name = (T 'AI chat'); Target = $PythonW; Args = '-m aitext.cli open chat'; Icon = 'ai-chat'; Info = (T 'Ask the AI anything (also Ctrl+Alt+C)') }
    @{ Name = (T 'Screen text'); Target = $PythonW; Args = '-m aitext.cli open screen'; Icon = 'ai-screen'; Info = (T 'Read, translate or explain the text in a part of the screen (also Ctrl+Alt+S)') }
    @{ Name = (T 'Clipboard history'); Target = $PythonW; Args = '-m aitext.cli open clip'; Icon = 'ai-clip'; Info = (T 'What you copied earlier, found by meaning (also Ctrl+Alt+V)') }
    @{ Name = (T 'AI Explorer'); Target = $PythonW; Args = '-m aitext.cli explorer'; Icon = 'ai-explorer'; Info = (T 'Find files by what they are about; summarise them or ask about them') }
    @{ Name = (T 'AI Editor'); Target = $PythonW; Args = '-m aitext.cli editor'; Icon = 'ai-editor'; Info = (T 'Say what you want and the AI writes the PowerShell, batch or Python code; it explains, fixes and runs it') }
    @{ Name = (T 'PC check'); Target = (Join-Path $env:SystemRoot 'System32\cmd.exe'); Args = ('/c ""{0}" check --hours 24 & pause"' -f $AiDiagExe); Icon = 'ai-check'; Info = (T 'Read the last day of Windows records and explain the problems') }
    @{ Name = (T 'AI setup'); Target = $AiSetupExe; Args = '--pause'; Icon = 'ai-setup'; Info = (T 'Talk with the AI about which features this PC needs, and turn them back on') }
)
$Shortcuts = @(foreach ($icon in $Icons) {
    Join-Path ([Environment]::GetFolderPath('Desktop')) ($icon.Name + '.lnk')
    Join-Path $StartMenuDir ($icon.Name + '.lnk')
})
# Earlier versions put "AI setup" straight into the Start menu's Programs folder.
$OldShortcuts = @(Join-Path ([Environment]::GetFolderPath('Programs')) ((T 'AI setup') + '.lnk'))
# Shows "What the AI can do" once, at the next sign-in (after Atlas's restart).
$RunOnceKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce'
$RunOnceName = 'AISuiteGuide'

# The right-click menu (keys under HKCU, written with .NET: '*' is a wildcard to PowerShell's paths).
# Single: one window per click, not one per selected file.
$EditorExtensions = @('.ps1', '.psm1', '.bat', '.cmd', '.py', '.txt', '.md', '.json', '.ini', '.log', '.csv', '.xml')
$Menus = @(
    @{ Key = 'Software\Classes\*\shell\AISuite.Ask'; Text = (T 'Summarise or ask with AI'); Icon = 'ai-explorer'; Command = ('"{0}" -m aitext.cli explorer "%1"' -f $PythonW) }
    @{ Key = 'Software\Classes\Directory\shell\AISuite.Ask'; Text = (T 'Summarise or ask with AI'); Icon = 'ai-explorer'; Command = ('"{0}" -m aitext.cli explorer "%1"' -f $PythonW) }
) + @(foreach ($extension in $EditorExtensions) {
    @{ Key = "Software\Classes\SystemFileAssociations\$extension\shell\AISuite.Edit"; Text = (T 'Open in AI Editor'); Icon = 'ai-editor'; Command = ('"{0}" -m aitext.cli editor "%1"' -f $PythonW) }
})

# "ai" in Command Prompt and PowerShell: bin\ai.cmd, on the user's PATH.
$BinDir = Join-Path $SuiteRoot 'bin'

function Set-UserPathEntry([string]$Dir, [bool]$Present) {
    <# Add or remove a folder in the user's PATH. Read and written as REG_EXPAND_SZ, so entries
       like %USERPROFILE%\... stay as they are. True when PATH changed. #>
    $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Environment')
    try {
        $raw = [string]$key.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        $parts = @($raw -split ';' | Where-Object { $_ -and ($_.TrimEnd('\') -ne $Dir.TrimEnd('\')) })
        if ($Present) { $parts += $Dir }
        $new = $parts -join ';'
        if ($new -eq $raw) { return $false }
        $key.SetValue('Path', $new, [Microsoft.Win32.RegistryValueKind]::ExpandString)
        return $true
    } finally { $key.Close() }
}

function Send-EnvironmentChange {
    <# Tell Windows the user environment changed (new windows then see the new PATH). Setting a user
       variable through .NET sends that message; this one is set and removed at once. #>
    [Environment]::SetEnvironmentVariable('AISUITE_REFRESH', '1', 'User')
    [Environment]::SetEnvironmentVariable('AISUITE_REFRESH', $null, 'User')
}

# name, module and arguments, when it runs, what it is. Local: only when Ollama runs on this PC.
$Tasks = @(
    @{ Name = 'ollama'; Module = 'aisetup.ollama_serve'; Args = ''; Trigger = 'logon'; Local = $true; Label = (T 'Ollama server, without a window') }
    @{ Name = 'notify'; Module = 'ainotify.cli'; Args = 'run'; Trigger = 'logon'; Label = (T 'Notifications (ainotify)') }
    @{ Name = 'search'; Module = 'aisearch.cli'; Args = 'serve'; Trigger = 'logon'; Label = (T 'Meaning search server (aisearch)') }
    @{ Name = 'text'; Module = 'aitext.cli'; Args = 'hotkeys'; Trigger = 'logon'; Label = (T 'Hotkeys: proofread, translate, AI chat, screen text, clipboard history (aitext)') }
    @{ Name = 'index'; Module = 'aisearch.cli'; Args = 'index'; Trigger = 'daily'; Label = (T 'Search index update (daily at 3:00)') }
    @{ Name = 'diag'; Module = 'aidiag.cli'; Args = 'check --hours 1 --notify'; Trigger = 'hourly'; Label = (T 'Diagnosis (hourly)') }
)

function Get-SuiteTasks {
    <# The tasks this PC uses: the Ollama server task only when the AI runs on this PC. #>
    $remote = -not (Test-LocalUrl (Get-LlmUrl))
    return @($Tasks | Where-Object { -not ($_.Local -and $remote) })
}

function Write-Step([string]$Message) { Write-Host "`n== $Message" -ForegroundColor Cyan }
function Write-Ok([string]$Message) { Write-Host "  OK  $Message" -ForegroundColor Green }
function Write-Warn([string]$Message) { Write-Host "  !!  $Message" -ForegroundColor Yellow }

function Confirm-Choice([string]$Question, [bool]$Default = $true) {
    $hint = if ($Default) { '[Y/n]' } else { '[y/N]' }
    $answer = Read-Host "  $Question $hint"
    if ([string]::IsNullOrWhiteSpace($answer)) { return $Default }
    $answer = $answer.Trim().ToLower()
    return $answer.StartsWith('y') -or $answer -eq (T 'y').ToLower()
}

function Get-SuiteProcesses {
    # pythonw processes started through launch.pyw from this folder, and their child processes.
    # The venv's pythonw.exe is a small stub that starts the real Python with the same command
    # line, so each tool shows up as two processes; each is listed once.
    $all = Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'"
    $mine = @($all | Where-Object { $_.CommandLine -and $_.CommandLine -like "*$Launcher*" })
    $ids = @($mine | ForEach-Object { $_.ProcessId })
    $children = @($all | Where-Object { $ids -contains $_.ParentProcessId })
    return @($mine + $children | Sort-Object ProcessId -Unique)
}

function Stop-SuiteTask([string]$Name) {
    <# One tool: its task, and its processes (the stub Task Scheduler started and the real Python
       under it; both have 'launch.pyw <name>' on their command line). #>
    Stop-ScheduledTask -TaskPath $TaskPath -TaskName $Name -ErrorAction SilentlyContinue
    $pattern = 'launch\.pyw"?\s+' + [regex]::Escape($Name) + '\s'
    $procs = @(Get-SuiteProcesses | Where-Object { $_.CommandLine -match $pattern })
    foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    foreach ($p in $procs) { Wait-Process -Id $p.ProcessId -Timeout 5 -ErrorAction SilentlyContinue }
}

# Where the LLM runs: AISUITE_LLM_URL (this window or the user's setting), else Ollama on this PC.
function Get-LlmUrl {
    foreach ($value in @($env:AISUITE_LLM_URL, [Environment]::GetEnvironmentVariable('AISUITE_LLM_URL', 'User'))) {
        if ($value) { return $value.TrimEnd('/') }
    }
    return 'http://127.0.0.1:11434'
}

function Get-LlmApi {
    foreach ($value in @($env:AISUITE_API, [Environment]::GetEnvironmentVariable('AISUITE_API', 'User'))) {
        if ($value) { return $value.ToLower() }
    }
    return 'ollama'
}

function Test-LocalUrl([string]$Url) {
    return ([Uri]$Url).Host -in @('127.0.0.1', 'localhost', '::1', '[::1]')
}

function Get-OllamaModels([string]$Url) {
    <# Model names Ollama at $Url has (an empty list when it has none yet), or $null when it
       doesn't answer. The comma keeps an empty list from being unrolled into $null, which would
       read as "doesn't answer" right after Ollama is installed. #>
    try { return , @((Invoke-RestMethod -Uri "$Url/api/tags" -TimeoutSec 10 -UseBasicParsing).models | ForEach-Object { [string]$_.name }) }
    catch { return $null }
}

function Get-OllamaExe {
    <# ollama.exe on this PC, or $null. Looks where the installer puts it before PATH, because a
       window opened before Ollama was installed has an old PATH. #>
    $candidate = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
    if (Test-Path -LiteralPath $candidate) { return $candidate }
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
    $cmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Stop-OllamaApp([int]$WaitSeconds = 0) {
    <# This build runs the Ollama server itself, without a window (the \aisuite\ollama task).
       Ollama's own app opens a chat window, starts at every sign-in and downloads updates in
       the background, so it is closed and taken out of the startup folder. It stays installed
       and can be opened from the Start menu. Right after installing, the installer starts the
       app a moment later: -WaitSeconds waits for it. #>
    for ($i = 0; $i -lt $WaitSeconds -and -not (Get-Process -Name 'ollama app' -ErrorAction SilentlyContinue); $i++) { Start-Sleep -Seconds 1 }
    if ($WaitSeconds -gt 0) { Start-Sleep -Seconds 2 }   # it puts itself in the startup folder as it starts
    # The app's server keeps running without the app, so it goes too, with its model runners:
    # the server is then started by the \aisuite\ollama task. Found before the app closes, while
    # the app is still its parent.
    $app = @(Get-Process -Name 'ollama app' -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })
    $stray = @(Get-StrayOllamaServer)
    if ($app -or $stray) {
        Stop-ProcessTree ($app + $stray)
        Start-Sleep -Seconds 2   # so the next check doesn't see a server that is just going away
    }
    $startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'Ollama.lnk'
    if (Test-Path -LiteralPath $startup) { Remove-Item -LiteralPath $startup -Force -ErrorAction SilentlyContinue }
}

function Get-StrayOllamaServer {
    <# Ids of `ollama serve` processes started by Ollama's app, running or already closed (their
       parent is gone). The \aisuite\ollama task's server has its launcher as parent, and a server
       started by hand in a window that is still open is left alone too. #>
    $all = @(Get-CimInstance Win32_Process)
    $byId = @{}
    foreach ($p in $all) { $byId[[int]$p.ProcessId] = $p }
    foreach ($p in $all) {
        if ($p.Name -ne 'ollama.exe' -or $p.CommandLine -notmatch '\sserve(\s|$)') { continue }
        $parent = $byId[[int]$p.ParentProcessId]
        # A parent id can be reused by a newer process: then the real parent is gone.
        if (-not $parent -or $parent.Name -eq 'ollama app.exe' -or $parent.CreationDate -gt $p.CreationDate) {
            [int]$p.ProcessId
        }
    }
}

function Stop-ProcessTree([int[]]$Id) {
    <# Stops these processes and everything they started. #>
    $all = @(Get-CimInstance Win32_Process)
    $stop = New-Object Collections.Generic.List[int]
    $next = @($Id)
    while ($next.Count) {
        foreach ($i in $next) { if (-not $stop.Contains($i)) { $stop.Add($i) } }
        $next = @($all | Where-Object { $next -contains [int]$_.ParentProcessId -and -not $stop.Contains([int]$_.ProcessId) } |
            ForEach-Object { [int]$_.ProcessId })
    }
    foreach ($i in $stop) { Stop-Process -Id $i -Force -ErrorAction SilentlyContinue }
}

function Get-AppPackageName {
    <# The packaged app (MSIX) this window runs inside, or $null. Inside one, writes to
       %LOCALAPPDATA% and %APPDATA% go to the app's own private copy, so the setup and Atlas
       Manager would put their files where nothing else finds them. #>
    try {
        if (-not ('AiSuite.AppModel' -as [type])) {
            Add-Type -Namespace AiSuite -Name AppModel -MemberDefinition @'
[DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
public static extern int GetCurrentPackageFullName(ref int length, System.Text.StringBuilder name);
'@
        }
        $length = 0
        if ([AiSuite.AppModel]::GetCurrentPackageFullName([ref]$length, $null) -ne 15700) {   # APPMODEL_ERROR_NO_PACKAGE
            $name = New-Object Text.StringBuilder ($length + 1)
            [void][AiSuite.AppModel]::GetCurrentPackageFullName([ref]$length, $name)
            return $name.ToString()
        }
    } catch { }
    # A window started by a packaged app can lack the package identity and still have its writes
    # redirected (the Claude app's shell does), so that is checked directly as well.
    return Get-RedirectingPackage
}

function Get-RedirectingPackage {
    <# The package (its folder under %LOCALAPPDATA%\Packages) whose private copy gets this
       window's writes to %LOCALAPPDATA%, or $null: an empty file is written, looked for there,
       and removed. %APPDATA% is redirected together with it. #>
    $name = "aisuite-probe-$([guid]::NewGuid().ToString('N')).tmp"
    $probe = Join-Path $env:LOCALAPPDATA $name
    try {
        [IO.File]::WriteAllText($probe, '')
        $hit = @(Resolve-Path -Path (Join-Path $env:LOCALAPPDATA "Packages\*\LocalCache\Local\$name") -ErrorAction SilentlyContinue) |
            Select-Object -First 1
        if ($hit) { return (($hit.Path -split '\\Packages\\', 2)[1] -split '\\', 2)[0] }
        return $null
    } catch { return $null }
    finally { Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue }
}

function Wait-QuietProcess([Diagnostics.Process]$Process) {
    <# Waits for a program that shows nothing while it works, and says every 20 seconds that the
       setup is still going, so the window doesn't look finished. #>
    $watch = [Diagnostics.Stopwatch]::StartNew()
    while (-not $Process.WaitForExit(20000)) {
        Write-Still $watch
    }
}

function Invoke-Quiet([string]$FilePath, [string[]]$ArgumentList) {
    <# Runs a program in this window and returns its exit code; meanwhile Wait-QuietProcess says
       the setup is still going. The arguments must not contain spaces. #>
    $process = Start-Process -FilePath $FilePath -ArgumentList $ArgumentList -NoNewWindow -PassThru
    $null = $process.Handle   # without it, the exit code is lost once the program ends
    Wait-QuietProcess $process
    $process.WaitForExit()
    return $process.ExitCode
}

function Write-Still([Diagnostics.Stopwatch]$Watch) {
    $t = $Watch.Elapsed
    Write-Host ('  ' + (T '… still working ({minutes} min {seconds} s). Don''t close this window.' @{ minutes = [int][Math]::Floor($t.TotalMinutes); seconds = $t.Seconds })) -ForegroundColor DarkGray
}

function Test-ModelPresent([string[]]$Have, [string]$Model) {
    return ($Have -contains $Model) -or ($Have -contains "${Model}:latest")
}

function Find-Uv {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $local = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
    if (Test-Path $local) { return $local }
    return $null
}

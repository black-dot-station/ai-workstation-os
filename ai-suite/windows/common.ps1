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
# What start.ps1 leaves for the Atlas package: the plan of features to keep, and proof that
# the AI is ready (the package won't install without it).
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
# Start menu and desktop shortcuts to the setup assistant.
$Shortcuts = @(
    (Join-Path ([Environment]::GetFolderPath('Programs')) ((T 'AI setup') + '.lnk')),
    (Join-Path ([Environment]::GetFolderPath('Desktop')) ((T 'AI setup') + '.lnk'))
)

# name, module and arguments, when it runs, what it is
$Tasks = @(
    @{ Name = 'notify'; Module = 'ainotify.cli'; Args = 'run'; Trigger = 'logon'; Label = (T 'Notifications (ainotify)') }
    @{ Name = 'search'; Module = 'aisearch.cli'; Args = 'serve'; Trigger = 'logon'; Label = (T 'Meaning search server (aisearch)') }
    @{ Name = 'text'; Module = 'aitext.cli'; Args = 'hotkeys'; Trigger = 'logon'; Label = (T 'Hotkeys: proofread, translate, AI chat, screen text, clipboard history (aitext)') }
    @{ Name = 'index'; Module = 'aisearch.cli'; Args = 'index'; Trigger = 'daily'; Label = (T 'Search index update (daily at 3:00)') }
    @{ Name = 'diag'; Module = 'aidiag.cli'; Args = 'check --hours 1 --notify'; Trigger = 'hourly'; Label = (T 'Diagnosis (hourly)') }
)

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
    <# Model names Ollama at $Url has, or $null when it doesn't answer. #>
    try { return @((Invoke-RestMethod -Uri "$Url/api/tags" -TimeoutSec 10 -UseBasicParsing).models | ForEach-Object { [string]$_.name }) }
    catch { return $null }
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

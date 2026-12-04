<#
.SYNOPSIS
    The first thing to run on a fresh Windows (Start-Here.cmd runs this): sets up the local
    AI, talks about which features to keep, then opens Atlas Manager with this build's package.
.DESCRIPTION
    Atlas changes nothing until the end, and the PC is finished when Atlas restarts it:
      1. The AI suite is copied to C:\aisuite and set up (setup.ps1): uv, Python, Ollama and
         both models. The AI is required, so any failure stops here.
      2. A conversation with the AI decides which of this build's cuts the PC keeps
         (aisetup plan). The plan goes to %ProgramData%\AtlasAI\plan.json.
      3. %ProgramData%\AtlasAI\ready.json records that the AI works; the package refuses to
         install without it.
      4. Atlas Manager opens with the package next to Start-Here.cmd. Atlas applies the
         plan during its install.
    Run it as the user who will use the PC; Atlas Manager asks for administrator rights itself.
.EXAMPLE
    Start-Here.cmd
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File aisuite\windows\start.ps1 -Keep bluetooth,printing -Unattended
#>
param(
    [string]$Dist,                    # folder with the .atlaspkg (default: the folder above the suite)
    [string]$InstallDir = 'C:\aisuite',
    [string]$Keep,                    # feature ids to keep, without the conversation ('' keeps nothing)
    [switch]$Unattended,              # no questions
    [switch]$NoAtlas                  # get everything ready but don't open Atlas Manager
)

. (Join-Path $PSScriptRoot 'common.ps1')

# Atlas Manager 0.6.2, the release this package is built for.
$ManagerUrl = 'https://github.com/Atlas-OS/Atlas/releases/download/0.6.2/AtlasManager.exe'
$ManagerSha256 = '26c1152dafaa5e500fbfc27f0e4305c4ad94c46ab0d847dfb6cb72b9fef35d81'

$SourceRoot = $SuiteRoot
if (-not $Dist) { $Dist = Split-Path -Parent $SourceRoot }

function Stop-Start([string]$Message) {
    Write-Host "  XX  $Message" -ForegroundColor Red
    Write-Host (T 'Atlas was not installed. Fix the problem above and run Start-Here.cmd again; finished steps are skipped.') -ForegroundColor Red
    exit 1
}

Write-Host (T 'AtlasOS with local AI: setup') -ForegroundColor White
$package = Get-AppPackageName
if ($package) {
    Stop-Start (T 'This window runs inside an app ({app}), where Windows keeps the files the setup writes away from everything else. Open Start-Here.cmd from File Explorer instead.' @{ app = $package })
}
Write-Host (T 'First the local AI is set up, then you decide with it which Windows features this PC keeps, and then Atlas Manager installs Atlas.')
Write-Host (T 'This installs uv, Python, Ollama and the AI models (several GB to download). Nothing is changed on Windows until Atlas Manager runs.')
if (-not $Unattended -and -not (Confirm-Choice (T 'Start?'))) { exit 1 }
Write-Host ''
Write-Host (T 'This takes about 10 to 30 minutes. Some steps show nothing for a few minutes: please don''t close this window.') -ForegroundColor Yellow
Write-Host (T 'When everything is done, Atlas Manager opens and this window closes by itself. If something goes wrong, a red message stays here.') -ForegroundColor Yellow

# ---------------------------------------------------------------------------
Write-Step (T 'A. The AI suite in {path}' @{ path = $InstallDir })
$resolvedSource = (Resolve-Path -LiteralPath $SourceRoot).Path.TrimEnd('\')
$resolvedTarget = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
if ($resolvedSource -ne $resolvedTarget) {
    # The environment and the translations made on this PC stay; everything else is updated.
    & robocopy.exe $resolvedSource $resolvedTarget /E /NFL /NDL /NJH /NJS /NP /XD .venv lang __pycache__ .pytest_cache /XF *.pyc | Out-Null
    if ($LASTEXITCODE -ge 8) { Stop-Start (T 'The AI suite could not be copied to {path} (robocopy {code}).' @{ path = $InstallDir; code = $LASTEXITCODE }) }
    Get-ChildItem -LiteralPath $resolvedTarget -Recurse -File | Unblock-File -ErrorAction SilentlyContinue
    Write-Ok (T 'Copied to {path}' @{ path = $InstallDir })
}
# From here on the installed copy is the suite (its translations, its Python).
$SuiteRoot = $resolvedTarget
$PythonW = Join-Path $SuiteRoot '.venv\Scripts\pythonw.exe'
$AiSetupExe = Join-Path $SuiteRoot '.venv\Scripts\aisetup.exe'

& powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File (Join-Path $SuiteRoot 'windows\setup.ps1') -Unattended
if ($LASTEXITCODE -ne 0) { Stop-Start (T 'The AI setup did not finish.') }
$script:SuiteMessages = $null   # setup may have made a translation for this language

# Where the AI is and which model it uses. setup.ps1 saves these for the user, but this window
# was started before that (from Explorer, whose environment is older still), so they are read
# from the user's settings here and handed to the tools explicitly.
$llmUrl = Get-LlmUrl
$model = [Environment]::GetEnvironmentVariable('AISUITE_MODEL', 'User')
if (-not $model) { $model = $DefaultModel }
$env:AISUITE_LLM_URL = $llmUrl
$env:AISUITE_MODEL = $model

# ---------------------------------------------------------------------------
Write-Step (T 'B. Which features this PC keeps')
$planArgs = @('plan', '--url', $llmUrl, '--model', $model)
# One argument: Windows PowerShell drops an empty one ('' = keep nothing) on its way to the program.
if ($PSBoundParameters.ContainsKey('Keep')) { $planArgs += "--keep=$Keep" }
elseif ($Unattended) { Stop-Start (T '-Unattended needs -Keep (the features to keep, or '''' for none).') }
& $AiSetupExe @planArgs
if ($LASTEXITCODE -ne 0) { Stop-Start (T 'No plan was saved.') }

# ---------------------------------------------------------------------------
Write-Step (T 'C. Checking the AI')
$models = @($model, $DefaultEmbedModel)
$have = Get-OllamaModels $llmUrl
if ($null -eq $have) { Stop-Start (T 'Ollama at {url} doesn''t answer. Start Ollama and run this again.' @{ url = $llmUrl }) }
foreach ($name in $models) {
    if (-not (Test-ModelPresent $have $name)) { Stop-Start (T '{model} is missing from Ollama.' @{ model = $name }) }
    Write-Ok (T '{model} is ready' @{ model = $name })
}
if (-not (Test-Path -LiteralPath $PythonW)) { Stop-Start (T '{path} is missing. Check the package install in step 3.' @{ path = $PythonW }) }
$ready = [ordered]@{
    version   = 1
    suiteRoot = $SuiteRoot
    llmUrl    = $llmUrl
    models    = $models
    user      = "$env:USERDOMAIN\$env:USERNAME"
    checked   = (Get-Date).ToUniversalTime().ToString('o')
}
New-Item -ItemType Directory -Force -Path $AtlasAiDir | Out-Null
$readyPath = Join-Path $AtlasAiDir 'ready.json'
[IO.File]::WriteAllText($readyPath, ($ready | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
Write-Ok (T 'The AI is ready ({path})' @{ path = $readyPath })

# ---------------------------------------------------------------------------
Write-Step (T 'D. Atlas Manager')
$package = Get-ChildItem -LiteralPath $Dist -Filter '*.atlaspkg' -File -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $package) { Stop-Start (T 'No .atlaspkg file is in {path}.' @{ path = $Dist }) }
Write-Ok (T 'Package: {name}' @{ name = $package.Name })

function Test-Manager([string]$Path) {
    return (Test-Path -LiteralPath $Path) -and ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -eq $ManagerSha256)
}
$manager = Join-Path $Dist 'AtlasManager.exe'
if (-not (Test-Manager $manager)) {
    $manager = Join-Path $AtlasAiDir 'AtlasManager.exe'
    if (-not (Test-Manager $manager)) {
        Write-Host ('  ' + (T 'Downloading Atlas Manager 0.6.2 from GitHub…'))
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -Uri $ManagerUrl -OutFile $manager -UseBasicParsing
        } catch {
            Stop-Start (T 'Atlas Manager could not be downloaded: {error}' @{ error = $_.Exception.Message })
        }
        if (-not (Test-Manager $manager)) {
            Remove-Item -LiteralPath $manager -Force -ErrorAction SilentlyContinue
            Stop-Start (T 'The downloaded Atlas Manager is not the expected file (SHA-256 differs).')
        }
    }
}
Write-Ok (T 'Atlas Manager: {path}' @{ path = $manager })

if ($NoAtlas) {
    Write-Host ''
    Write-Host (T 'Ready. -NoAtlas was given, so Atlas Manager is not opened.')
    exit 0
}
# Elevated right away (Windows asks once); declined, it opens normally and asks for the
# rights itself before it installs.
$managerArgs = @('--package', "`"$($package.FullName)`"")
try { Start-Process -FilePath $manager -ArgumentList $managerArgs -Verb RunAs -ErrorAction Stop }
catch { Start-Process -FilePath $manager -ArgumentList $managerArgs }
Write-Host ''
Write-Host (T 'Atlas Manager is opening with the package. Install it there: Atlas applies the features you chose to keep, and the PC restarts when it is done.')
Write-Host (T 'After the restart the AI tools start at sign-in. "AI setup" in the Start menu changes the features later.')
# This window closes now (Start-Here.cmd): left open, it keeps Atlas Manager from updating
# Windows Terminal while it gets Windows ready.
exit 0

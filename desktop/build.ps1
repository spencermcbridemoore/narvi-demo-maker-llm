<#
Builds the desktop grader (DESKTOP_PLAN.md) and checks the result.

Run it in Windows PowerShell 5.1 from any folder:
    powershell -ExecutionPolicy Bypass -File "<repository>\desktop\build.ps1"

Steps:
  1. The desktop's own Python environment (.venv-desktop), with backend\requirements-desktop-build.txt.
  2. The UI (npm run build:desktop) into frontend\dist-desktop.
  3. PyInstaller: desktop\dist\RubricGrader\RubricGrader.exe and the files next to it.
  4. The smoke test: the built app opens its window, its page reaches the API with the launch token,
     a request without the token is refused, and the window closes. It uses a temporary data folder,
     so the real one (%LOCALAPPDATA%\RubricGrader) is left alone.
  5. A zip of the built folder: desktop\dist\RubricGrader-<version>.zip.

Needs Python 3.12 (the py launcher) and Node 22 on the PATH.
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root ".venv-desktop"
$Python = Join-Path $Venv "Scripts\python.exe"

function Step($text) { Write-Host ""; Write-Host "== $text" }
function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)." } }

Step "Python environment: $Venv"
if (-not (Test-Path $Python)) {
    & py -3.12 -m venv $Venv
    Check "Making the Python environment"
}
& $Python -m pip install --quiet --disable-pip-version-check -r (Join-Path $Root "backend\requirements-desktop-build.txt")
Check "Installing the Python packages"

Step "The UI: frontend\dist-desktop"
# npm.cmd, not npm: in Windows PowerShell "npm" runs npm's npm.ps1, which re-reads the command
# line itself and garbles the arguments.
Push-Location (Join-Path $Root "frontend")
try {
    & npm.cmd run build:desktop
    Check "Building the UI"
} finally {
    Pop-Location
}

Step "PyInstaller: desktop\dist\RubricGrader"
& $Python -m PyInstaller (Join-Path $PSScriptRoot "RubricGrader.spec") --noconfirm --clean `
    --distpath (Join-Path $PSScriptRoot "dist") --workpath (Join-Path $PSScriptRoot "build")
Check "PyInstaller"
$App = Join-Path $PSScriptRoot "dist\RubricGrader"
$Exe = Join-Path $App "RubricGrader.exe"

Step "Smoke test of the built app"
$SmokeData = Join-Path $env:TEMP ("RubricGrader-smoke-" + [guid]::NewGuid().ToString("N"))
$Smoke = Start-Process -FilePath $Exe -ArgumentList @("--smoke-test", "--data-dir", "`"$SmokeData`"") -Wait -PassThru
$SmokeLog = Join-Path $SmokeData "logs\desktop.log"
if (Test-Path $SmokeLog) { Get-Content $SmokeLog | Select-Object -Last 3 }
Remove-Item -Recurse -Force $SmokeData -ErrorAction SilentlyContinue
if ($Smoke.ExitCode -ne 0) { throw "The smoke test failed (exit code $($Smoke.ExitCode))." }
Write-Host "Smoke test passed."

Step "Zip"
$Version = (& $Python -c "import sys; sys.path.insert(0, r'$Root\backend'); from app.desktop import VERSION; print(VERSION)").Trim()
Check "Reading the version"
$Zip = Join-Path $PSScriptRoot "dist\RubricGrader-$Version.zip"
if (Test-Path $Zip) { Remove-Item -Force $Zip }
Compress-Archive -Path $App -DestinationPath $Zip
$SizeMB = [math]::Round(((Get-ChildItem $App -Recurse | Measure-Object Length -Sum).Sum / 1MB), 1)
$ZipMB = [math]::Round(((Get-Item $Zip).Length / 1MB), 1)
Write-Host ""
Write-Host "Built: $Exe ($SizeMB MB in the folder)"
Write-Host "Zip:   $Zip ($ZipMB MB)"

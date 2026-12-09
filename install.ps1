# NEXUS on this computer (Windows), in one line from PowerShell:
#   irm https://github.com/Twheeler1442/nexus/raw/main/install.ps1 | iex
# or, from a downloaded copy of the repository:  powershell -ExecutionPolicy Bypass -File install.ps1
#
# Installs into %LOCALAPPDATA%\NEXUS (a private Python environment), adds NEXUS to the Start menu and the desktop
# (it opens in its own window), then starts it. Your data lives in %USERPROFILE%\.nexus, apart from the program.
$ErrorActionPreference = "Stop"
$Repo = "https://github.com/Twheeler1442/nexus"
$App = if ($env:NEXUS_APP_DIR) { $env:NEXUS_APP_DIR } else { Join-Path $env:LOCALAPPDATA "NEXUS" }

$Py = if (Get-Command py -ErrorAction SilentlyContinue) { "py" } elseif (Get-Command python -ErrorAction SilentlyContinue) { "python" } else { $null }
if (-not $Py) { throw "NEXUS needs Python 3.10 or newer: https://www.python.org/downloads/ (tick 'Add python.exe to PATH')" }
& $Py -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if ($LASTEXITCODE) { throw "NEXUS needs Python 3.10 or newer: https://www.python.org/downloads/" }

Write-Host "Installing NEXUS into $App"
& $Py -m venv $App
$VPy = Join-Path $App "Scripts\python.exe"
& $VPy -m pip install --quiet --upgrade pip
$Local = (Test-Path "pyproject.toml") -and (Select-String -Path "pyproject.toml" -Pattern '^name = "nexus"' -Quiet)
if ($Local) { & $VPy -m pip install --quiet "$((Get-Location).Path)[keychain,metrics]" }
else { & $VPy -m pip install --quiet "nexus[keychain,metrics] @ $Repo/archive/refs/heads/main.zip" }

$Ico = & $VPy -c "import nexus, pathlib; print(pathlib.Path(nexus.__file__).parent / 'web' / 'icons' / 'nexus.ico')"
$Shell = New-Object -ComObject WScript.Shell
foreach ($Dir in @([Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop"))) {
  $Lnk = $Shell.CreateShortcut((Join-Path $Dir "NEXUS.lnk"))
  $Lnk.TargetPath = Join-Path $App "Scripts\pythonw.exe"
  $Lnk.Arguments = "-m nexus app"
  $Lnk.IconLocation = $Ico
  $Lnk.Description = "NEXUS personal intelligence environment"
  $Lnk.Save()
}
Write-Host "Done. NEXUS is in the Start menu and on the desktop. Starting it now..."
Start-Process (Join-Path $App "Scripts\pythonw.exe") -ArgumentList "-m", "nexus", "app"

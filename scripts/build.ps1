# Build ModUndo.exe and pack dist\ModUndo-v1.0-win64.zip.
$ErrorActionPreference = "Stop"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root

$venvPython = Join-Path $root ".venv\Scripts\python.exe"
if (Test-Path $venvPython) {
    Remove-Item -Recurse -Force (Join-Path $root ".venv")
}

python -m venv .venv
& $venvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed with exit code $LASTEXITCODE." }
& $venvPython -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "pip install failed with exit code $LASTEXITCODE." }
& $venvPython -m pip install -e .
if ($LASTEXITCODE -ne 0) { throw "pip install -e . failed with exit code $LASTEXITCODE." }

& $venvPython -m PyInstaller --clean --noconfirm modundo.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE." }

$distFolder = Join-Path $root "dist\ModUndo"
if (-not (Test-Path (Join-Path $distFolder "ModUndo.exe"))) {
    throw "dist\ModUndo\ModUndo.exe was not created."
}

# License texts travel with the archive.
Copy-Item (Join-Path $root "LICENSE"), (Join-Path $root "THIRD_PARTY.md") $distFolder
$licenses = Join-Path $distFolder "licenses"
New-Item -ItemType Directory -Force $licenses | Out-Null
$basePrefix = & $venvPython -c "import sys; print(sys.base_prefix)"
if ($LASTEXITCODE -ne 0) { throw "Reading Python base prefix failed." }
$pythonLicense = Join-Path $basePrefix "LICENSE.txt"
if (-not (Test-Path $pythonLicense)) { throw "Python LICENSE.txt not found at $pythonLicense" }
Copy-Item $pythonLicense (Join-Path $licenses "Python-LICENSE.txt")

$zipPath = Join-Path $root "dist\ModUndo-v1.0-win64.zip"
if (Test-Path $zipPath) {
    Remove-Item -Force $zipPath
}
Compress-Archive -Path (Join-Path $distFolder "*") -DestinationPath $zipPath

Write-Host "Built $distFolder and $zipPath"

# Builds Soundboard.exe with PyInstaller and zips it for a GitHub release.
# Usage:  powershell -ExecutionPolicy Bypass -File build_exe.ps1
# Output: dist\Soundboard\Soundboard.exe and dist\OBS-Soundboard-v<version>-windows.zip

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$version = (Select-String -Path soundboard.py -Pattern '^__version__ = "(.+)"').Matches[0].Groups[1].Value

python -m PyInstaller --noconfirm --clean --windowed --onedir `
    --name Soundboard --icon soundboard.ico `
    --add-data "soundboard.ico;." `
    soundboard.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Copy-Item LICENSE dist\Soundboard\LICENSE.txt

$zip = "dist\OBS-Soundboard-v$version-windows.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path dist\Soundboard -DestinationPath $zip
Write-Host "Built $zip"

# 一键打包：产物在 _pkg\dist\终端电台\
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$ico = Join-Path $PSScriptRoot "radio.ico"
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --windowed `
    --name 终端电台 --icon $ico --add-data "$ico;." `
    --distpath _pkg\dist --workpath _pkg\build --specpath _pkg main.py
Write-Host "完成：_pkg\dist\终端电台\"

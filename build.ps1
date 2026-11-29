# Build AudioDL.exe (single file, no console window) into .\dist
#
#   powershell -ExecutionPolicy Bypass -File .\build.ps1
#
# Output: .\dist\AudioDL.exe
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location $root
try {
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
        throw 'python not found in PATH'
    }

    Write-Host '[1/2] installing pyinstaller ...' -ForegroundColor Cyan
    python -m pip install --upgrade --quiet pyinstaller

    # 注意：--specpath 会改变相对路径的基准目录，所以图标和版本文件必须给绝对路径
    $icon = Join-Path $root 'icons\deepseek.ico'
    $ver = Join-Path $root 'version_info.txt'

    Write-Host '[2/2] building AudioDL.exe ...' -ForegroundColor Cyan
    python -m PyInstaller `
        --onefile `
        --noconsole `
        --clean `
        --noconfirm `
        --name AudioDL `
        --icon $icon `
        --version-file $ver `
        --distpath dist `
        --workpath build `
        --specpath build `
        audio_dl.py

    $exe = Join-Path $root 'dist\AudioDL.exe'
    if (-not (Test-Path $exe)) { throw 'build finished but dist\AudioDL.exe is missing' }
    $size = [math]::Round((Get-Item $exe).Length / 1MB, 1)
    Write-Host "`nOK: $exe ($size MB)" -ForegroundColor Green
}
finally {
    Pop-Location
}

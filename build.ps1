# Build MediaDL.exe (single file, no console window) into .\dist
#
#   powershell -ExecutionPolicy Bypass -File .\build.ps1
#
# Output: .\dist\MediaDL.exe
#
# 实际打包参数都在 MediaDL.spec 里（excludes 列表 + 过滤掉系统自带的
# VC 运行时 DLL）。用 Microsoft Store 版 Python 构建时这一步能少 ~1.1 MB。
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location $root
try {
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
        throw 'python not found in PATH'
    }

    Write-Host '[1/2] installing pyinstaller ...' -ForegroundColor Cyan
    $ErrorActionPreference = 'Continue'
    $installedVersion = python -m PyInstaller --version 2>$null
    $ErrorActionPreference = 'Stop'
    if ($LASTEXITCODE -ne 0 -or "$installedVersion".Trim() -ne '6.22.3') {
        python -m pip install --quiet pyinstaller==6.22.3
        if ($LASTEXITCODE -ne 0) { throw 'Failed to install pinned PyInstaller' }
    }

    Write-Host '[2/2] building MediaDL.exe ...' -ForegroundColor Cyan
    python -m PyInstaller MediaDL.spec `
        --clean `
        --noconfirm `
        --distpath dist `
        --workpath build

    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
    $exe = Join-Path $root 'dist\MediaDL.exe'
    if (-not (Test-Path $exe)) { throw 'build finished but dist\MediaDL.exe is missing' }
    $size = [math]::Round((Get-Item $exe).Length / 1MB, 1)
    Write-Host "`nOK: $exe ($size MB)" -ForegroundColor Green
}
finally {
    Pop-Location
}

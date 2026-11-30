# Build MediaDL.exe (single file, no console window) into .\dist
#
#   powershell -ExecutionPolicy Bypass -File .\build.ps1
#
# Output: .\dist\MediaDL.exe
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

    # 裁体积：去掉确定用不到的标准库，8.3 MB -> 7.4 MB。
    # 千万别加 unicodedata（socket.getfqdn 要 encodings.idna）和 zipfile
    # （PyInstaller 自己的 runtime hook pyi_rth_inspect 要它），加了 exe 一启动就崩。
    $exclude = @(
        'tkinter', '_tkinter', 'unittest', 'test', 'pydoc', 'doctest', 'lib2to3',
        'sqlite3', 'multiprocessing', 'concurrent', 'asyncio', 'distutils',
        'setuptools', 'pkg_resources', 'curses', 'xml', 'xmlrpc',
        'decimal', 'bz2', 'lzma', '_bz2', '_lzma', '_decimal'
    )
    $excludeArgs = @($exclude | ForEach-Object { "--exclude-module=$_" })

    Write-Host '[2/2] building MediaDL.exe ...' -ForegroundColor Cyan
    python -m PyInstaller `
        --onefile `
        --noconsole `
        --clean `
        --noconfirm `
        --optimize 2 `
        --name MediaDL `
        --icon $icon `
        --version-file $ver `
        --distpath dist `
        --workpath build `
        --specpath build `
        @excludeArgs `
        audio_dl.py

    $exe = Join-Path $root 'dist\MediaDL.exe'
    if (-not (Test-Path $exe)) { throw 'build finished but dist\MediaDL.exe is missing' }
    $size = [math]::Round((Get-Item $exe).Length / 1MB, 1)
    Write-Host "`nOK: $exe ($size MB)" -ForegroundColor Green
}
finally {
    Pop-Location
}

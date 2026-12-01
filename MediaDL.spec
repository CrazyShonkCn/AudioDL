# -*- mode: python ; coding: utf-8 -*-
#
# PyInstaller 打包脚本（单文件、无控制台窗口）。
#   python -m PyInstaller MediaDL.spec --distpath dist --workpath build --noconfirm
#
# 与旧版 build.ps1 的命令行写法相比，这里多做了两件事：
#   1. excludes 列表原样保留（去掉用不到的标准库）；
#   2. 过滤掉 Windows 自带的 VC 运行时 / API set 转发 DLL。用 Microsoft Store
#      版 Python 构建时 PyInstaller 会把 ucrtbase.dll 和几十个 api-ms-win-*.dll
#      打进包里，Windows 10/11 本来就有这些文件，纯属白胖 ~0.7 MB。
#
# 千万别加 unicodedata（socket.getfqdn 要 encodings.idna）和 zipfile
# （PyInstaller 自己的 runtime hook pyi_rth_inspect 要它），加了 exe 一启动就崩。
import os

EXCLUDES = [
    'tkinter', '_tkinter', 'unittest', 'test', 'pydoc', 'doctest', 'lib2to3',
    'sqlite3', 'multiprocessing', 'concurrent', 'asyncio', 'distutils',
    'setuptools', 'pkg_resources', 'curses', 'xml', 'xmlrpc',
    'decimal', 'bz2', 'lzma', '_bz2', '_lzma', '_decimal',
]

# 只按文件名匹配：这些 DLL 全部由 Windows 系统提供。
SKIP_SYSTEM_DLLS = (
    'ucrtbase.dll',
    'vcruntime140',
    'msvcp140',
    'api-ms-win-crt-',
    'api-ms-win-core-',
    'api-ms-win-security-',
)

here = SPECPATH if 'SPECPATH' in globals() else os.path.dirname(os.path.abspath(SPEC))

a = Analysis(
    ['audio_dl.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=2,
)

_kept = []
for entry in a.binaries:
    name = os.path.basename(str(entry[0])).lower()
    if any(name.startswith(prefix) for prefix in SKIP_SYSTEM_DLLS):
        continue
    _kept.append(entry)
a.binaries = _kept

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='MediaDL',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=os.path.join(here, 'version_info.txt'),
    icon=[os.path.join(here, 'icons', 'deepseek.ico')],
)

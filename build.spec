# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller 打包配置（Linux 文件助手）

用法：
    pyinstaller --noconfirm --clean build.spec

打包参数已固定在这里：单文件、无控制台窗口、带图标、排除用不到的大库。
产物：dist/Linux文件助手.exe
"""

import os

# tkinterdnd2 自带 PyInstaller hook，打包时需把它的 tkdnd 平台 dll 一起收进来。
# 这里显式指向它的 hook 目录，避免某些环境下 PyInstaller 没自动发现。
_TKDND_HOOKS = os.path.join(
    os.getcwd(), ".venv", "Lib", "site-packages",
    "tkinterdnd2", "__pyinstaller",
)
_hookspath = [_TKDND_HOOKS] if os.path.isdir(_TKDND_HOOKS) else []

a = Analysis(
    ["sftp_manager.py", "remote_fs.py"],
    pathex=["."],
    binaries=[],
    datas=[("icon.ico", ".")],
    hiddenimports=[
        "paramiko",
        "cryptography",
        "tkinter",
        "tkinterdnd2",
        "tkinterdnd2.TkinterDnD",
    ],
    hookspath=_hookspath,
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "matplotlib", "numpy", "pandas", "scipy", "PIL",
        "duckdb", "pytest", "IPython",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Linux文件助手",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # 不弹黑色控制台窗口
    disable_windowed_traceback=False,
    icon="icon.ico",
)

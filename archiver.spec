# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（单文件 .exe）。

用法：
    py -m PyInstaller --noconfirm --clean archiver.spec
产物：
    dist/桌面文件智能归档管家.exe

兼容 PyInstaller 5.x / 6.x（已验证 5.13.2）。
"""
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = [("ui", "ui")]
# reportlab 依赖内置字体数据文件
datas += collect_data_files("reportlab")
# pythonnet 的 .NET 运行时依赖（Python.Runtime.dll 及 netstandard 等），
# 缺失会导致打包后 clr 加载失败：Failed to resolve Python.Runtime.Loader.Initialize
datas += collect_data_files("pythonnet")

hiddenimports = [
    "sqlite3",
    "clr",
    "clr_loader",
    "pythonnet",
    "webview.platforms.winforms",
    "webview.platforms.edgechromium",
    "webview.platforms.mshtml",
]
hiddenimports += collect_submodules("webview")

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas"],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="桌面文件智能归档管家",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # 无控制台黑窗
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

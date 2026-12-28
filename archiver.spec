# -*- mode: python ; coding: utf-8 -*-
"""运行 python build_exe.py 构建，发布环境为 Python 3.12 x64、PyInstaller 6。"""
from pathlib import Path
import ssl
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = [("ui", "ui"), ("LICENSE", ".")]
datas += collect_data_files("reportlab")
# webview 是 pywebview 对应的导入名。显式包含桥接脚本，兼容不同的打包钩子。
datas += collect_data_files("webview", subdir="js")
datas += collect_data_files("pythonnet")
# Some Python distributions load a local distrust list beside ssl.py whenever
# an SSLContext is constructed. Preserve it at the same relative location.
ssl_policy = Path(ssl.__file__).with_name("codex-rejected-cas.pem")
if ssl_policy.is_file():
    datas.append((str(ssl_policy), "."))

hiddenimports = [
    "sqlite3", "clr", "clr_loader", "pythonnet",
    "webview.platforms.winforms", "webview.platforms.edgechromium",
    "webview.platforms.mshtml", "PIL.Image", "PIL.ImageOps", "PIL.ImageDraw", "PIL.ImageFont",
] + collect_submodules("win32ctypes")

a = Analysis(
    ["main.py"], pathex=[], binaries=[], datas=datas, hiddenimports=hiddenimports,
    hookspath=[], runtime_hooks=[], excludes=["tkinter", "matplotlib", "numpy", "pandas"],
    noarchive=False,
)
exe = EXE(
    PYZ(a.pure), a.scripts, a.binaries, a.datas, [],
    name="desktop-file-archiver", icon="build/icon.ico", version="installer/version.txt",
    debug=False, strip=False, upx=False, console=False,
)

# -*- coding: utf-8 -*-
"""统一管理应用路径：兼容源码运行与 PyInstaller 打包运行两种形态。

- RESOURCE_DIR：只读资源目录（打包后指向临时解压目录 _MEIPASS），用于读取 ui/ 静态文件。
- APP_HOME   ：程序所在目录（源码运行时为项目根目录，打包后为 exe 所在目录）。
- DATA_DIR   ：可写的数据库目录，优先使用“程序同级 data/”（绿色便携），
               若同级不可写（如安装在 Program Files）则回退到用户本地应用数据目录。
"""
import os
import sys


def _base_dir() -> str:
    """源码运行时的项目根目录（本文件所在目录）。"""
    return os.path.dirname(os.path.abspath(__file__))


def _is_frozen() -> bool:
    return getattr(sys, "frozen", False)


# 只读资源目录（ui 静态文件从这里读取）
RESOURCE_DIR = getattr(sys, "_MEIPASS", _base_dir()) if _is_frozen() else _base_dir()

# 程序主目录
APP_HOME = os.path.dirname(sys.executable) if _is_frozen() else _base_dir()


def _pick_data_dir() -> str:
    """选择一个可写的 data 目录。"""
    candidates = [os.path.join(APP_HOME, "data")]

    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        candidates.append(os.path.join(local_appdata, "DesktopFileArchiver", "data"))

    for path in candidates:
        try:
            os.makedirs(path, exist_ok=True)
            probe = os.path.join(path, ".write_probe")
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(probe)
            return path
        except Exception:
            continue

    # 最后兜底：用户主目录
    fallback = os.path.join(os.path.expanduser("~"), "DesktopFileArchiver", "data")
    os.makedirs(fallback, exist_ok=True)
    return fallback


DATA_DIR = _pick_data_dir()
# 允许通过环境变量覆盖数据库路径（便于自动化测试使用独立库）
DB_PATH = os.environ.get("ARCHIVER_DB") or os.path.join(DATA_DIR, "archiver.db")
INDEX_HTML = os.path.join(RESOURCE_DIR, "ui", "index.html")


def ensure_dirs() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    # 支持测试或高级用户通过 ARCHIVER_DB 把数据库放到任意位置
    db_dir = os.path.dirname(os.path.abspath(DB_PATH))
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

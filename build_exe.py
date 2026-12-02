# -*- coding: utf-8 -*-
"""打包入口包装器。

背景：Python 3.10.0 自带的 dis 模块在处理某些较大的字节码常量表时存在已知缺陷
（dis._get_const_info 会抛 IndexError: tuple index out of range，Pillow 的 Image.py 会触发），
导致 PyInstaller 在分析阶段崩溃。这里在调用 PyInstaller 之前对其做一次安全兜底补丁，
只影响打包期的静态分析，不影响应用运行。

用法：
    py build_exe.py
等价于：
    py -m PyInstaller --noconfirm --clean archiver.spec
"""
import dis
import sys

if not getattr(dis, "_archiver_safe_patched", False):
    _orig_get_const_info = dis._get_const_info

    def _safe_get_const_info(arg, const_list):
        try:
            return _orig_get_const_info(arg, const_list)
        except IndexError:
            # 越界常量仅用于 LOAD_CONST，对导入关系分析无影响，安全跳过
            return (None, "")

    dis._get_const_info = _safe_get_const_info
    dis._archiver_safe_patched = True

from PyInstaller.__main__ import run  # noqa: E402

if __name__ == "__main__":
    argv = sys.argv[1:]
    spec = "archiver.spec"
    if argv and argv[0].endswith(".spec"):
        spec = argv.pop(0)
    args = [spec, "--noconfirm", "--clean"] + argv
    run(args)

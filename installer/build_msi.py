"""在已构建 EXE 的项目中运行 python installer/build_msi.py [WiX 3.14 bin 目录]。"""
import os
from pathlib import Path
import re
import subprocess
import sys


def build(wix):
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    meta = Path("installer/version.txt").read_text(encoding="utf8")
    version = re.search(r"'ProductVersion', '(\d+\.\d+\.\d+)'", meta).group(1)
    if f"v{version}</b>" not in Path("ui/index.html").read_text(encoding="utf8"):
        raise SystemExit("界面版本与程序文件版本不一致")
    license_text = Path("LICENSE").read_text(encoding="ascii").strip()
    license_text = license_text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    Path("build/license.rtf").write_text(
        r"{\rtf1\ansi\deff0{\fonttbl{\f0\fswiss Segoe UI;}}\f0\fs18 "
        + license_text.replace("\n", "\\par\n") + "}", encoding="ascii")
    subprocess.run([str(wix / "candle.exe"), "-nologo", "-arch", "x64",
                    f"-dAppVersion={version}", "-out", "build/Archiver.wixobj",
                    "installer/Archiver.wxs"], check=True)
    subprocess.run([str(wix / "light.exe"), "-nologo", "-ext", "WixUIExtension",
                    "-ext", "WixUtilExtension", "-cultures:zh-cn", "-spdb",
                    "-out", "dist/desktop-file-archiver.msi", "build/Archiver.wixobj"], check=True)


if __name__ == "__main__":
    bin_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(os.environ["WIX"]) / "bin"
    build(bin_dir.resolve())

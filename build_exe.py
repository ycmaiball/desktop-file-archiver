"""在项目根目录执行 python build_exe.py，生成 Windows x64 便携程序。"""
from pathlib import Path
import sys

from PIL import Image, ImageDraw
from PyInstaller.__main__ import run


def make_icon():
    """绘制纸质归档盒，在小图标尺寸下保留高对比度。"""
    target = Path("build/icon.ico")
    target.parent.mkdir(exist_ok=True)
    canvas = Image.new("RGBA", (256, 256))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((4, 4, 252, 252), 52, "#223c34")
    draw.rounded_rectangle((57, 47, 199, 90), 10, "#d6b982")
    draw.rounded_rectangle((43, 67, 213, 116), 10, "#fff9eb")
    draw.rounded_rectangle((34, 91, 222, 207), 16, "#f1dfb9")
    draw.rounded_rectangle((28, 88, 228, 121), 9, "#fff8e5")
    draw.rounded_rectangle((89, 142, 167, 179), 9, "#b5452d")
    draw.rounded_rectangle((103, 156, 153, 165), 4, "#fff8e5")
    canvas.save(target, sizes=[(n, n) for n in (16, 20, 24, 32, 48, 64, 128, 256)])


if __name__ == "__main__":
    make_icon()
    run(["archiver.spec", "--noconfirm", "--clean", *sys.argv[1:]])

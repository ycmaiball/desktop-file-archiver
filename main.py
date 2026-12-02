# -*- coding: utf-8 -*-
"""应用入口：创建并启动 pywebview 桌面窗口。"""
import logging
import os
import sys
import threading
import traceback

import webview

from api import Api
from paths import INDEX_HTML, DATA_DIR


def _log_error(exc_type, exc_value, exc_tb):
    """把未捕获异常写入 data/error.log，便于排查，界面不崩溃。"""
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(os.path.join(DATA_DIR, "error.log"), "a", encoding="utf-8") as f:
            f.write("=" * 60 + "\n")
            traceback.print_exception(exc_type, exc_value, exc_tb, file=f)
    except Exception:
        pass


def _setup_logging():
    """把 pywebview / 线程内的异常也落到 data/app.log。"""
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        logging.basicConfig(
            filename=os.path.join(DATA_DIR, "app.log"),
            level=logging.DEBUG,
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
            encoding="utf-8",
        )
    except Exception:
        pass


sys.excepthook = _log_error


def _thread_excepthook(args):
    _log_error(args.exc_type, args.exc_value, args.exc_traceback)


threading.excepthook = _thread_excepthook


def main():
    _setup_logging()
    api = Api()
    window = webview.create_window(
        "桌面文件智能归档管家",
        url=INDEX_HTML,
        js_api=api,
        width=1220,
        height=820,
        min_size=(1000, 660),
        background_color="#0f172a",
        text_select=False,
    )
    api.set_window(window)

    # 优先使用 EdgeChromium 内核（现代 CSS/JS 支持最好），不可用时自动回退。
    try:
        webview.start(debug=False, gui="edgechromium")
    except Exception:
        logging.exception("edgechromium 启动失败，回退默认内核")
        try:
            webview.start(debug=False)
        except Exception:
            logging.exception("默认内核启动失败")
            raise


if __name__ == "__main__":
    main()

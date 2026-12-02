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


def _probe(window):
    """仅在 ARCHIVER_PROBE=1 时启用：自检 JS 桥接是否注入成功（用于打包后验证）。"""
    if os.environ.get("ARCHIVER_PROBE") != "1":
        return
    import time
    # 等待窗口真正就绪（单文件 exe 首次解包较慢），否则 evaluate_js 会抛
    # WebViewException: Main window failed to start
    ready = False
    for _ in range(90):
        try:
            window.evaluate_js("1")
            ready = True
            break
        except Exception:
            time.sleep(1)
    if not ready:
        logging.error("PROBE: window never became ready")
        return
    time.sleep(1)
    try:
        info = window.evaluate_js(
            "JSON.stringify({has: !!window.pywebview, api: !!(window.pywebview&&window.pywebview.api),"
            "keys:(window.pywebview&&window.pywebview.api)?Object.keys(window.pywebview.api):[],"
            "status:(document.querySelector('#aiStatus .txt')||{}).textContent,ready:document.readyState})"
        )
        logging.error("PROBE_INFO %s", info)
    except Exception:
        logging.exception("PROBE_INFO failed")
    try:
        window.evaluate_js(
            "window.__probe='pending';(async()=>{try{const r=await window.pywebview.api.get_bootstrap();"
            "window.__probe='BOOT:'+JSON.stringify({ok:r.ok,data_dir:r.data_dir});}"
            "catch(e){window.__probe='ERR:'+String(e)}})();"
        )
        for _ in range(20):
            time.sleep(0.5)
            val = window.evaluate_js("window.__probe")
            if val and val != "pending":
                logging.error("PROBE_BOOT %s", val)
                break
        window.evaluate_js("document.querySelector('.nav-item[data-page=\"history\"]').click();")
        time.sleep(1.5)
        hist = window.evaluate_js(
            "JSON.stringify({title:(document.getElementById('pageTitle')||{}).textContent,"
            "active:!!document.querySelector('#page-history.active'),"
            "stats:(document.querySelector('#page-history')||{innerText:''}).innerText.slice(0,160)})"
        )
        logging.error("PROBE_HISTORY %s", hist)
    except Exception:
        logging.exception("PROBE failed")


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
        webview.start(_probe, window, debug=False, gui="edgechromium")
    except Exception:
        logging.exception("edgechromium 启动失败，回退默认内核")
        try:
            webview.start(_probe, window, debug=False)
        except Exception:
            logging.exception("默认内核启动失败")
            raise


if __name__ == "__main__":
    main()

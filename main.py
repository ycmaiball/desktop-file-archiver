# -*- coding: utf-8 -*-
"""应用入口：创建并启动 pywebview 桌面窗口。"""
import logging
import os
import socket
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
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
            encoding="utf-8",
        )
    except Exception:
        pass


sys.excepthook = _log_error


def _thread_excepthook(args):
    _log_error(args.exc_type, args.exc_value, args.exc_traceback)


threading.excepthook = _thread_excepthook


# Chromium 禁止访问的端口（摘自 net/base/port_util.cc，含 6665-6669 等）。
# pywebview 默认随机取端口，一旦落到这些端口，WebView2 会显示
# 「无法访问此页面 ERR_UNSAFE_PORT」，所以这里由我们自己挑选安全端口。
_CHROMIUM_UNSAFE_PORTS = {
    1, 7, 9, 11, 13, 15, 17, 19, 20, 21, 22, 23, 25, 37, 42, 43, 53, 69, 77, 79,
    87, 95, 101, 102, 103, 104, 109, 110, 111, 113, 115, 117, 119, 123, 135, 137,
    139, 143, 161, 179, 389, 427, 465, 512, 513, 514, 515, 526, 530, 531, 532,
    540, 548, 554, 556, 563, 587, 601, 636, 989, 990, 993, 995, 1719, 1720, 1723,
    2049, 3659, 4045, 5060, 5061, 6000, 6566, 6665, 6666, 6667, 6668, 6669, 6697,
    10080,
}


def _pick_http_port() -> int:
    """挑一个空闲且 Chromium 允许访问的本地端口，供 pywebview 加载静态页面。"""
    for _ in range(60):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if port not in _CHROMIUM_UNSAFE_PORTS:
            return port
    raise RuntimeError("无法找到可用的本地端口")


def _probe(window):
    """打包后自测，仅在显式开启时检查桥接、数据库和页面切换，随后关闭窗口。"""
    if os.environ.get("ARCHIVER_PROBE") != "1":
        return
    import time
    try:
        # 在打包后的环境中验证 TLS 依赖，离线运行，不使用任何接口密钥。
        import ssl
        import requests
        ssl.create_default_context(cafile=requests.certs.where())
        logging.info("PROBE_TLS_OK")
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            if window.evaluate_js("typeof booted !== 'undefined' && booted"):
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("前端未能读取数据库")
        window.evaluate_js("document.querySelector('.nav-item[data-page=history]').click()")
        ok = window.evaluate_js(
            "!!document.querySelector('#page-history.active') && "
            "typeof window.pywebview.api.prepare_analysis === 'function' && "
            "typeof window.pywebview.api.find_files === 'function' && "
            "typeof window.pywebview.api.compare_versions === 'function' && "
            "typeof loadVersions === 'function' && "
            "typeof loadFinder === 'function' && typeof runAnalyze === 'function'"
        )
        if not ok:
            raise RuntimeError("未能打开记录页或加载分析组件")
        # 仅在发布测试指定了独立空库时，验证包内的文档依赖及真实 JS 参数传递。
        if os.environ.get("ARCHIVER_PROBE_SAMPLES") == "1" and os.environ.get("ARCHIVER_DB"):
            _probe_samples(window)
            _probe_versions(window)
        logging.info("PROBE_OK bootstrap history review finder versions")
    except Exception:
        logging.exception("PROBE_FAILED")
    finally:
        window.destroy()


def _probe_samples(window):
    import json
    import tempfile
    import time
    import scanner
    from finder import Finder
    from sample_gen import generate_sample_folder
    with tempfile.TemporaryDirectory() as root:
        batch = generate_sample_folder(root)
        if len(batch.get("created", [])) != 10:
            raise RuntimeError("生成多格式自测文件失败")
        sample = scanner.scan_folder(root, vision_enabled=True)
        docs = [f for f in sample["files"] if f["summary"]]
        images = [f for f in sample["files"] if f["thumb"]]
        logging.info("PROBE_SAMPLES docs=%d images=%d", len(docs), len(images))
        if len(docs) != 8 or len(images) != 2:
            raise RuntimeError("打包后文档或图像依赖不可用")
        index = Finder()
        source = index.add(index.choose(root)["token"], False, True)["source"]
        try:
            window.evaluate_js(
                "window.__sampleTest=false;"
                "(async()=>{const api=window.pywebview.api;"
                "const r=await api.scan(" + json.dumps(root) + ", false);"
                "document.querySelector('.nav-item[data-page=finder]').click();"
                "const f=await api.find_files('平衡二叉树', {source:" + str(source) + "}, [], 1);"
                "window.__sampleTest=!!(r.ok && r.items.length===10 && r.revision && "
                "document.querySelector('#page-finder.active') && f.ok && f.total>0);})();"
            )
            for _ in range(100):
                if window.evaluate_js("window.__sampleTest"):
                    logging.info("PROBE_FINDER body=ok fts=%s", index.fts)
                    return
                time.sleep(0.1)
            raise RuntimeError("打包后扫描预览或正文寻档未就绪")
        finally:
            index.remove(source)


def _probe_versions(window):
    """只使用探针生成的临时材料，验证打包后的 BLOB 读写、桥接比较和恢复。"""
    from pathlib import Path
    import tempfile
    import time
    from version_store import Versions
    from sample_gen import generate_version_files

    with tempfile.TemporaryDirectory() as root:
        root = os.path.realpath(root)
        paths = generate_version_files(root)
        versions = Versions()
        choice = versions.prepare(paths)
        result = versions.save(choice["token"], [0, 1, 2, 3], 3, "自测")
        doc = result["doc"]
        items = versions.library(doc)["items"]
        try:
            if len(items) != 3 or result["skipped"] != 1:
                raise RuntimeError("版本去重自检失败")
            second, last = items[1]["id"], items[0]["id"]
            recovered = versions.restore(items[-1]["id"], root)
            if Path(recovered["path"]).read_bytes() != Path(paths[0]).read_bytes():
                raise RuntimeError("恢复版本内容不一致")
            window.evaluate_js(
                "window.__versionTest=false;"
                "document.querySelector('.nav-item[data-page=versions]').click();"
                f"(async()=>{{const r=await window.pywebview.api.compare_versions({second},{last});"
                "window.__versionTest=!!(r.ok && r.counts.added===2 && r.counts.changed===1);})();")
            for _ in range(100):
                if window.evaluate_js("window.__versionTest && !!document.querySelector('#page-versions.active .v-row')"):
                    logging.info("PROBE_VERSIONS saved=3 skipped=1 diff=ok restore=ok")
                    return
                time.sleep(.1)
            raise RuntimeError("版本管理界面或差异比较自检失败")
        finally:
            versions.remove(doc, 0, items[0]["id"])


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
        background_color="#f1ece0",
        text_select=False,
        hidden=os.environ.get("ARCHIVER_PROBE") == "1",
    )
    api._attach_window(window)

    # 优先使用 EdgeChromium 内核（现代 CSS/JS 支持最好），不可用时自动回退。
    try:
        # 显式传入安全端口，避免随机端口命中 Chromium 禁用端口（ERR_UNSAFE_PORT）
        webview.start(_probe, window, debug=False, gui="edgechromium", http_port=_pick_http_port())
    except Exception:
        logging.exception("edgechromium 启动失败，回退默认内核")
        try:
            webview.start(_probe, window, debug=False, http_port=_pick_http_port())
        except Exception:
            logging.exception("默认内核启动失败")
            raise


if __name__ == "__main__":
    main()

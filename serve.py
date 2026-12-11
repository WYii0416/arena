#!/usr/bin/env python
"""本地服务器：手机访问 + 打开页面时自动更新数据。

用法：
    python serve.py                  # 默认 8080 端口
    python serve.py --port 9000      # 换个端口
    python serve.py --open           # 顺便在本机弹浏览器
    python serve.py --no-update      # 关掉自动更新，只做静态服务器

自动更新的规则：页面打开时向本机问一句「今天的数据更过吗」，没更过就
后台跑 collect.py + merge.py，跑完自动刷新。已经更过就直接用缓存，
不会重复请求接口。

手机访问 http://<打印出来的局域网IP>:8080/mobile.html
"""
import argparse
import functools
import http.server
import json
import os
import re
import socket
import socketserver
import subprocess
import sys
import threading
import time
import webbrowser
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "页面")
SRC = os.path.join(HERE, "源码")

# 更新状态：单线程执行，页面轮询这里
STATE = {
    "running": False,
    "message": "",
    "error": "",
    "started_at": 0,
    "finished_at": 0,
}
_LOCK = threading.Lock()
_ALLOW_UPDATE = True


def lan_ip():
    """拿本机在局域网里的地址（不会真的发包）。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def data_date():
    """读当前页面数据里记录的统计日期（YYYYMMDD），读不到返回空串。"""
    for rel, key in (("data/search_index.js", "cnDate"),
                     ("data/heroes.js", "dataDate")):
        p = os.path.join(ROOT, rel)
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                head = f.read(8192)
        except OSError:
            continue
        m = re.search(r'"%s"\s*:\s*"(\d{8})"' % key, head)
        if m:
            return m.group(1)
    return ""


def today():
    return time.strftime("%Y%m%d", time.localtime())


def _last_run_path():
    return os.path.join(ROOT, "data", ".last_update")


def last_run_day():
    """上一次自动更新跑完的日期。用它而不是 dataDate 来判断：
    官方经常到第 N 天才出第 N-1 天的数据，拿 dataDate 比会天天重跑。"""
    try:
        with open(_last_run_path(), encoding="utf-8") as f:
            return f.read().strip()[:8]
    except OSError:
        return ""


def mark_run():
    try:
        os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
        with open(_last_run_path(), "w", encoding="utf-8") as f:
            f.write(today())
    except OSError:
        pass


def status():
    dd = data_date()
    lr = last_run_day()
    with _LOCK:
        st = dict(STATE)
    return {
        "ok": True,
        "dataDate": dd,
        "lastRun": lr,
        "today": today(),
        # 今天还没跑过更新 → 需要跑；跑过就不管 dataDate 新旧
        "stale": lr != today(),
        "noData": not dd,
        "updating": st["running"],
        "message": st["message"],
        "error": st["error"],
        "failedAt": int(st["finished_at"]) if st["error"] else 0,
    }


def _run_update():
    """后台跑一次采集 + 合并。只有没在跑的时候会被调用。"""
    logs = []

    def note(msg):
        with _LOCK:
            STATE["message"] = msg

    try:
        for sub, step in (("源码", "collect.py"), ("源码", "merge.py"),
                          (".", "build_mobile.py")):
            path = os.path.join(HERE, sub, step) if sub != "." else os.path.join(HERE, step)
            if not os.path.isfile(path):
                if step == "build_mobile.py":
                    continue  # 没有单文件版就跳过，不影响主流程
                raise RuntimeError("找不到 %s" % path)
            note("正在运行 %s" % step)
            r = subprocess.run(
                [sys.executable, path],
                cwd=HERE,
                capture_output=True,
                timeout=1200,
            )
            out = (r.stdout or b"") + (r.stderr or b"")
            text = out.decode("utf-8", "replace").strip()
            logs.append("== %s (exit %d) ==\n%s" % (step, r.returncode, text))
            if r.returncode != 0:
                tail = text[-600:] if text else "无输出"
                raise RuntimeError("%s 失败：%s" % (step, tail))
        with _LOCK:
            STATE.update(running=False, error="", message="数据已更新",
                         finished_at=time.time())
        mark_run()
        print("[更新] 完成")
    except Exception as e:  # noqa: BLE001 - 任何失败都要回给页面
        with _LOCK:
            STATE.update(running=False, message="", error=str(e)[:500],
                         finished_at=time.time())
        print("[更新] 失败：%s" % e)
    finally:
        # 留一份日志，页面出问题时好查
        try:
            with open(os.path.join(ROOT, "data", "update.log"), "a",
                      encoding="utf-8") as f:
                f.write("\n%s\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                        "\n".join(logs) if logs else "(无输出)"))
        except OSError:
            pass


class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        # 允许页面用 file:// 或别的端口调这几个接口
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        super().end_headers()

    def log_message(self, fmt, *args):
        pass  # 安静模式，只打印启动信息

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/status":
            return self._json(status())
        if path == "/api/update":
            return self._json({"error": "请用 POST"}, 405)
        return super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/api/update":
            return self._json({"error": "not found"}, 404)
        if not _ALLOW_UPDATE:
            return self._json({"started": False, "reason": "已禁用自动更新"}, 200)

        with _LOCK:
            if STATE["running"]:
                return self._json({"started": False, "reason": "正在更新中"}, 200)
            force = "force=1" in (urlparse(self.path).query or "")
            if not force and last_run_day() == today() and not STATE["error"]:
                return self._json({"started": False, "reason": "今天已经更新过"}, 200)
            # 上次失败过就不要再自动重试，让用户自己决定
            if STATE["error"] and time.time() - STATE["finished_at"] < 1800:
                return self._json({"started": False,
                                   "reason": "半小时内刚失败过：%s" % STATE["error"]}, 200)
            STATE.update(running=True, message="准备中", error="", started_at=time.time())

        threading.Thread(target=_run_update, daemon=True).start()
        return self._json({"started": True})


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main(argv=None):
    global _ALLOW_UPDATE
    try:
        sys.stdout.reconfigure(line_buffering=True, errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="为本套页面起一个局域网服务器")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--open", action="store_true", help="同时在本机打开浏览器")
    ap.add_argument("--no-update", action="store_true",
                    help="关闭打开页面时的自动更新")
    a = ap.parse_args(argv)
    _ALLOW_UPDATE = not a.no_update

    if not os.path.isdir(ROOT):
        print("找不到页面目录：%s" % ROOT, file=sys.stderr)
        return 1

    handler = functools.partial(Handler, directory=ROOT)
    try:
        httpd = Server((a.host, a.port), handler)
    except OSError as e:
        print("端口 %s 起不来（可能被占用）：%s" % (a.port, e), file=sys.stderr)
        print("换一个端口试试：python serve.py --port %d" % (a.port + 1), file=sys.stderr)
        return 1

    ip = lan_ip()
    dd = data_date()
    print("斗魂竞技场数据工具 · 本地服务器")
    print("  电脑打开   http://127.0.0.1:%d/demo.html" % a.port)
    print("  手机打开   http://%s:%d/mobile.html      ← 单文件，最稳，推荐" % (ip, a.port))
    print("  当前数据   %s（%s）" % (dd or "无", "今天" if dd == today() else "不是今天"))
    if _ALLOW_UPDATE:
        print("  自动更新   开启 · 页面打开时若数据不是当天的会自动重跑采集")
    else:
        print("  自动更新   已关闭（--no-update）")
    print("  Ctrl+C 退出")
    print()
    print("手机打不开时依次排查：")
    print("  1) 手机和电脑连的是不是同一个 WiFi（不是手机流量）")
    print("  2) Windows 首次运行会弹防火墙提示，必须选「允许访问」")
    print("  3) 路由器若开了「AP 隔离 / 访客网络」，同一 WiFi 设备之间也不通，需关掉")
    print()

    if a.open:
        webbrowser.open("http://127.0.0.1:%d/demo.html" % a.port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

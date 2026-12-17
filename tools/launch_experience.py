"""从离线包或已安装网页依赖的源码目录启动正式探索服务。"""
import argparse
import os
from pathlib import Path
import socket
import sys
import threading
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
DEMO = "/home/?view=offline"


def wait_and_open(url, stop):
    # 不经过系统代理。服务和预编译页面都就绪后才交给浏览器。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(90):
        if stop.wait(0.25):
            return
        try:
            with opener.open(url, timeout=1) as page:
                if b'id="app"' not in page.read(65536):
                    continue
        except OSError:
            continue
        print("启动完成。如果浏览器没有自动打开，请访问", url, flush=True)
        if not stop.is_set():
            webbrowser.open(url)
        return
    print("启动较慢。可先打开 frontend/home/demo/pointatlas.mp4 观看录屏。", flush=True)


def main():
    args = argparse.ArgumentParser(description="指间万象 · 本地示例")
    args.add_argument("--no-browser", action="store_true", help="只启动服务，不打开浏览器")
    options = args.parse_args()
    if sys.version_info < (3, 12):
        raise SystemExit("需要 Python 3.12 或更高版本。建议直接使用含运行环境的 Windows 离线包。")
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    for asset in ["home/index.html", "explore.html", "assets/sample-eaves.jpg", "assets/explore.js"]:
        if not (ROOT / "frontend" / asset).is_file():
            raise SystemExit("缺少 " + asset + "，请先完整解压压缩包。")
    print("指间万象 | 正在打开屋脊兽互动示例，请保留此窗口。", flush=True)
    try:
        import uvicorn
        from run_explore import http_concurrency
        from backend.explore_web import app
    except ImportError as error:
        raise SystemExit("网页运行环境不完整。请使用完整 Windows 离线包，或按 README 安装网页依赖。\n" + str(error))
    # 由本机分配空闲端口，保留套接字直到服务接管，不抢占正在运行的开发服务。
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        host, port = sock.getsockname()
        url = f"http://{host}:{port}{DEMO}"
        print("本机预览", url, "\n按 Ctrl+C 结束体验。", flush=True)
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, proxy_headers=False,
                                limit_concurrency=http_concurrency(), access_log=False, log_level="warning"))
        stop = threading.Event()
        try:
            if not options.no_browser:
                threading.Thread(target=wait_and_open, args=(url, stop), daemon=True).start()
            server.run(sockets=[sock])
            if not server.started:
                raise SystemExit("本地服务启动失败，请查看以上提示。")
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()


if __name__ == "__main__":
    main()

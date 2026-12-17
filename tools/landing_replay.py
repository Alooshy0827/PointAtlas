"""后端服务与本地控制台的故障模拟回放。

用法：
    python -m tools.landing_replay
    python -m tools.landing_replay --strict

退出码：
    只要出现任意 FAIL 就返回 1（默认模式与 --strict 一致），全部 PASS/SKIP
    返回 0。默认模式过去即使有 FAIL 也返回 0，会让 CI/脚本漏掉回归，现已统一
    为「有 FAIL 即失败」。--strict 仍被接受以兼容既有命令，但当前不再改变
    退出码语义。

输出每个场景 PASS / FAIL / SKIP 与原因，最后给汇总。
"""
from __future__ import annotations

import argparse
import inspect
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

RESULTS: list[tuple[str, str, str]] = []


def record(name: str, ok: bool | None, detail: str = "") -> None:
    state = "SKIP" if ok is None else ("PASS" if ok else "FAIL")
    RESULTS.append((state, name, detail))
    print(f"[{state:4}] {name} — {detail}")


def run(name: str):
    """场景装饰器：任何未捕获异常都算 FAIL，不让回放脚本自己崩掉。"""
    def deco(fn):
        def wrapper():
            try:
                ok, detail = fn()
                record(name, ok, detail)
            except Exception as exc:
                record(name, False, f"场景自身异常 {type(exc).__name__}: {exc}")
        return wrapper
    return deco


@run("系统·/api/health 应带实例与 CPU 引擎状态")
def s_health_fields():
    try:
        from fastapi.testclient import TestClient
        from backend.main import app
        with TestClient(app) as client:
            data = client.get("/api/health").json()
        ok = "instance" in data and "cpu_engines" in data
        return ok, f"字段={sorted(data)[:8]}"
    except ImportError as exc:
        return None, f"TestClient 不可用：{exc}"
    except Exception as exc:
        return False, f"健康检查异常：{type(exc).__name__}: {exc}"


@run("系统·后台 TTS 任务应登记并可取消")
def s_task_tracking():
    from backend import scheduler as s
    src = inspect.getsource(s)
    ok = "add_done_callback" in src and "self.tasks[" in src
    return ok, "create_task 已登记 + done 回调清理" if ok else "self.tasks 声明后未使用，异常无人追踪"


@run("系统·页档案缓存应原子写且并发安全")
def s_cache_atomic():
    from backend.agents.retrieval import ContentCache, PageContent
    with tempfile.TemporaryDirectory(dir=str(ROOT / "data")) as td:
        cache = ContentCache()
        cache.cache_dir = Path(td)
        errors = []
        stop = threading.Event()

        def writer():
            for i in range(60):
                cache.put(PageContent(page_id="p", story="书页内容" * 400,
                                      text=str(i)))

        def reader():
            while not stop.is_set():
                p = cache.cache_dir / "p.json"
                if not p.exists():
                    continue
                try:
                    # Windows 上 os.replace 瞬间目标会被独占；这是瞬时状态，
                    # 放宽到 50 ms 只等它过去。真正要抓的是半截 JSON/持续占用。
                    for attempt in range(50):
                        try:
                            data = p.read_text(encoding="utf-8")
                        except OSError:
                            time.sleep(0.001)
                            continue
                        try:
                            json.loads(data)
                        except json.JSONDecodeError:
                            errors.append("JSONDecodeError")  # 真正的内容损坏
                        break
                    else:
                        errors.append("OSError_persistent")
                except UnicodeDecodeError:
                    errors.append("UnicodeDecodeError")

        t1 = threading.Thread(target=writer, daemon=True)
        t2 = threading.Thread(target=reader, daemon=True)
        t1.start(); t2.start(); t1.join(); stop.set(); t2.join(timeout=1)
        return not errors, (f"并发读写异常 {len(errors)} 次，"
                            f"类型={sorted(set(errors))}（期望 0）")


@run("系统·会话淘汰应清理回答音频/视频")
def s_dialogue_cleanup():
    from backend.agents import dialogue as dlg
    with tempfile.TemporaryDirectory(dir=str(ROOT / "data")) as td:
        root = Path(td) / "sessions"
        media = root / "replay" / "media"
        media.mkdir(parents=True)
        old = media / "old_answer.wav"
        old.write_bytes(b"RIFFfake")
        with mock.patch.object(dlg, "SESSION_ROOT", root):
            turn = {"user_audio": "", "page_image": "",
                    "answer_audio": str(old), "video_path": str(old)}
            dlg._drop_media(turn, "replay")
        gone = not old.exists()
        return gone, "answer_audio/video_path 已随轮次淘汰删除" if gone else "回答媒体残留，media/ 会无限膨胀"


@run("系统·ComfyUI 死进程应先清理再拉起")
def s_comfy_cleanup():
    from backend import resource as r
    src = inspect.getsource(r)
    ok = "poll() is not None" in src and "atexit" in src
    return ok, "启动前清死 proc + 退出时 atexit 回收" if ok else "半死进程可能双开抢显存"


@run("系统·视频全路线不可用应 2 秒内快速降级")
def s_video_fast_fail():
    from backend import resource
    from backend.agents import video_router, video_cloud
    t0 = time.perf_counter()
    with mock.patch.object(video_cloud, "cloud_status",
                           return_value={"configured": False,
                                         "provider": "none"}), \
         mock.patch.object(resource, "autostart_enabled", return_value=False), \
         mock.patch.object(resource.COMFY, "running", return_value=False):
        try:
            video_router.generate_page_video(
                ROOT / "data" / "books" / "missing.jpg", "测试")
            return False, "没有抛出降级错误"
        except Exception as exc:
            dt = (time.perf_counter() - t0) * 1000
            fast = dt < 2000 and "视频路线均不可用" in str(exc)
            return fast, f"{dt:.0f} ms 内返回：{str(exc)[:64]}"


@run("系统·MiniMax 长轮询超时应收敛")
def s_minimax_timeout():
    src = (ROOT / "backend" / "agents" / "video_comfy.py").read_text(
        encoding="utf-8")
    ok = "timeout: float = 600.0" in src and "1800.0" not in src
    return ok, "MiniMax 默认 600 s" if ok else "仍有 1800 s 级不可取消等待"


@run("界面·CSS 令牌/按需视频/降级提示应齐备")
def s_frontend():
    p = ROOT / "frontend" / "index.html"
    if not p.exists():
        return False, "副本缺 frontend/index.html"
    src = p.read_text(encoding="utf-8")
    need = ("--c-border:", "/api/page/${encodeURIComponent(pid)}/video",
            "data.degraded")
    missing = [k for k in need if k not in src]
    return not missing, (f"缺少={missing}" if missing
                         else "变量/按需视频/降级处理齐备")


@run("界面·视频成功响应应带浏览器可播放 URL")
def s_video_url():
    src = (ROOT / "backend" / "main.py").read_text(encoding="utf-8")
    ok = 'res["url"]' in src
    return ok, "video 路由已补 url" if ok else "前端拿不到可播放 URL"


@run("IP·刘看山三视图素材与状态切帧应可用")
def s_mascot_assets():
    assets = ROOT / "frontend" / "assets"
    need = ["kanshan-front.png", "kanshan-side.png", "kanshan-profile.png"]
    missing = [n for n in need if not (assets / n).exists()]
    html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    backend = (ROOT / "backend" / "main.py").read_text(encoding="utf-8")
    preview = ROOT / "frontend" / "mascot_preview.html"
    demo = preview.read_text(encoding="utf-8") if preview.is_file() else ""
    ok = (not missing and "setMascot" in html and '"/assets"' in backend
          and all(name in html and name in demo for name in need))
    return ok, (f"缺图={missing}，状态切帧已接线，预览页={preview.exists()}"
                if ok else f"缺图={missing} / 接线不完整")


@run("IP·/ 与 /assets 应同源返回页面和吉祥物图片")
def s_mascot_http():
    from fastapi.testclient import TestClient
    from backend.main import app
    with TestClient(app) as client:
        page = client.get("/")
        img = client.get("/assets/kanshan-front.png")
    ok = (page.status_code == 200 and "text/html" in page.headers.get("content-type", "")
          and img.status_code == 200
          and img.headers.get("content-type", "").startswith("image/"))
    return ok, (f"/ = {page.status_code}, /assets = {img.status_code} "
                f"({img.headers.get('content-type')})")


def main() -> int:
    ap = argparse.ArgumentParser(description="PointAtlas 落地故障回放")
    ap.add_argument("--strict", action="store_true",
                    help="兼容保留；有 FAIL 一律退出码 1（默认模式同样）")
    ap.parse_args()
    print("=== PointAtlas_dev 现实落地故障回放 ===")
    for fn in (s_health_fields, s_task_tracking, s_cache_atomic,
               s_dialogue_cleanup, s_comfy_cleanup, s_video_fast_fail,
               s_minimax_timeout, s_frontend, s_video_url,
               s_mascot_assets, s_mascot_http):
        fn()
    passed = sum(1 for s, _, _ in RESULTS if s == "PASS")
    failed = sum(1 for s, _, _ in RESULTS if s == "FAIL")
    skipped = sum(1 for s, _, _ in RESULTS if s == "SKIP")
    print(f"=== 汇总：PASS {passed} / FAIL {failed} / SKIP {skipped} "
          f"（共 {len(RESULTS)} 个场景）===")
    # 有 FAIL 就让调用方（CI/脚本）拿到非零退出码，默认模式也不例外。
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

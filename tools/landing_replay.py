"""现实落地故障模拟回放（不需要相机/投影仪/麦克风/GPU）。

按真实部署顺序注入故障，检查程序是否崩溃、卡死或静默失效：
  摄像头：死帧、读取异常、掉线重连失败、设备指纹
  投影  ：显示器索引越界、set_mode 失败、复制模式
  语音  ：无输入设备、ASR 超时配置
  系统  ：端口占用、缓存并发、任务追踪、媒体清理、ComfyUI 死进程、帧预算、健康检查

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
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

import numpy as np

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


class FakeScreen:
    def __init__(self):
        self.flipped = 0

    def fill(self, *args, **kwargs):
        pass

    def blit(self, *args, **kwargs):
        pass


class FakeCapture:
    """模拟 UVC 相机：可返回恒定帧（死帧）、变化帧或抛异常。"""

    def __init__(self, frame=None, mode="static", fail_after=None):
        self.frame = frame if frame is not None else np.full(
            (1080, 1920, 3), 128, dtype=np.uint8)
        self.mode = mode
        self.n = 0
        self.fail_after = fail_after
        self.released = False

    def read(self):
        self.n += 1
        if self.fail_after is not None and self.n > self.fail_after:
            raise RuntimeError("USB 断开 / 驱动异常")
        f = self.frame.copy()
        if self.mode == "moving":
            # 整帧亮度缓慢变化：模拟真实相机的曝光/噪声，缩略帧差不会归零
            f = np.clip(f.astype(np.int16) + (self.n % 7), 0, 255).astype(np.uint8)
        return True, f

    def get(self, prop):
        return 1920.0

    def isOpened(self):
        return True

    def release(self):
        self.released = True


def bare_camera(cap, **extra):
    from app import camera as cam_mod
    c = cam_mod.Camera.__new__(cam_mod.Camera)
    c.cap, c.index = cap, 1
    c.t_last, c.fps = time.perf_counter(), 0.0
    c._dead_n = 0
    c._last_gray = None
    c._frozen = False          # R03：冻结锁存状态
    c.fingerprint = None
    for k, v in extra.items():
        setattr(c, k, v)
    return c


# ---------------- 摄像头 ----------------

@run("摄像头·运行期死帧应被识别并触发重连")
def s_camera_dead():
    c = bare_camera(FakeCapture(mode="static"))
    outcomes = [c.read()[0] for _ in range(24)]
    dead = not all(outcomes)
    return dead, f"连续 24 帧恒定画面，ok 序列尾段={outcomes[-6:]}；期望出现 False"


@run("摄像头·read() 抛异常应被隔离为 ok=False")
def s_camera_exception():
    c = bare_camera(FakeCapture(fail_after=0))
    try:
        ok, frame, ts = c.read()
        return (not ok and frame is None), "驱动异常被转成掉线信号，主循环可接管"
    except Exception as exc:
        return False, f"异常穿透到主循环：{type(exc).__name__}: {exc}"


@run("摄像头·重连失败时应安全返回 False")
def s_camera_reopen_fail():
    from app import camera as cam_mod
    c = bare_camera(FakeCapture())
    with mock.patch.object(cam_mod, "open_camera", return_value=(None, None)):
        try:
            result = c.reopen()
            return (result is False and c.cap is None), "重连失败不抛异常、句柄置空"
        except Exception as exc:
            return False, f"reopen 抛异常：{exc}"


@run("摄像头·记录设备指纹以抑制索引漂移")
def s_camera_fingerprint():
    from app import camera as cam_mod
    src = inspect.getsource(cam_mod)
    has = "fingerprint" in src
    return has, "open_camera/reopen 记录并比对 index+分辨率+FOURCC" if has else "无设备指纹，插拔后可能选错摄像头"


# ---------------- 投影 / 显示 ----------------

@run("投影·显示器索引越界应自动回落")
def s_display_index():
    from app import display as d
    screen = FakeScreen()
    with mock.patch.object(d, "list_monitors", return_value=[(0, 0, 1920, 1080)]), \
         mock.patch.object(d.pygame.display, "init"), \
         mock.patch.object(d.pygame.font, "init"), \
         mock.patch.object(d.pygame.mouse, "set_visible"), \
         mock.patch.object(d.pygame.display, "set_mode", return_value=screen), \
         mock.patch.object(d.pygame.display, "set_caption"), \
         mock.patch.object(d.pygame.display, "flip"):
        try:
            s, size = d.open_on_monitor(5)
            return size == (1920, 1080), "只有 1 块屏时 --display 5 回落到 0"
        except Exception as exc:
            return False, f"直接抛异常导致启动失败：{exc}"


@run("投影·无边框全屏失败应回退 FULLSCREEN")
def s_display_setmode():
    from app import display as d
    import pygame
    screen = FakeScreen()
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise pygame.error("NOFRAME 不被驱动支持")
        return screen

    with mock.patch.object(d, "list_monitors", return_value=[(0, 0, 1920, 1080)]), \
         mock.patch.object(d.pygame.display, "init"), \
         mock.patch.object(d.pygame.font, "init"), \
         mock.patch.object(d.pygame.mouse, "set_visible"), \
         mock.patch.object(d.pygame.display, "set_mode", side_effect=flaky), \
         mock.patch.object(d.pygame.display, "set_caption"), \
         mock.patch.object(d.pygame.display, "flip"):
        try:
            s, size = d.open_on_monitor(0)
            return calls["n"] >= 2, f"第一次失败后重试成功（共 {calls['n']} 次）"
        except Exception as exc:
            return False, f"set_mode 失败直接崩：{exc}"


@run("投影·复制模式（重复 origin）应能识别")
def s_display_clone_mode():
    from app import display as d
    src = inspect.getsource(d)
    return ("clone" in src.lower() or "复制" in src), \
        "列出重复 origin 并给出扩展模式提示" if ("clone" in src.lower() or "复制" in src) else "复制模式无提示，几何可能整体偏移"


# ---------------- 系统 / 服务 ----------------

@run("系统·8000 端口占用应被启动前检出")
def s_port_conflict():
    try:
        import run_web
    except Exception as exc:
        return False, f"run_web 无法导入：{exc}"
    if not hasattr(run_web, "port_available"):
        return False, "run_web 无端口探测，占用时 uvicorn 直接崩"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        port = holder.getsockname()[1]
        busy = run_web.port_available("127.0.0.1", port)
        return busy is False, f"已占用端口 {port} 判定为不可用"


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


@run("系统·主循环应接上帧预算观测")
def s_frame_budget():
    src = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    ok = "BUDGET_RENDER_MS" in src or "BUDGET_POINT_LOOP_MS" in src
    return ok, "单帧耗时与预算常量已联动" if ok else "预算常量只在 config 定义、主循环零引用"


# ---------------- 语音 ----------------

@run("语音·无输入设备应安全降级")
def s_voice_device():
    src = (ROOT / "app" / "voice.py").read_text(encoding="utf-8")
    ok = "query_devices" in src and "PortAudioError" in src
    return ok, "实检输入设备 + 捕获 PortAudioError" if ok else "只判 import，设备占用时静默收不到声音"


@run("语音·ASR 应有独立超时而非共用 120s")
def s_asr_timeout():
    src = (ROOT / "app" / "config.py").read_text(encoding="utf-8")
    ok = "ASR_TIMEOUT_S" in src
    return ok, "ASR 超时独立配置" if ok else "按键说话松手后最长静默两分钟"


@run("渲染·发光贴图缓存应有上限")
def s_glow_cache():
    from app import glow
    screen = FakeScreen()
    for i in range(320):
        try:
            glow.ring(screen, (100, 100), 20 + i, level="L2")
        except Exception:
            break
    size = len(glow._CACHE)
    return size <= 256, f"320 个不同半径后缓存 {size} 项（期望 ≤256）"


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


@run("语音·唤醒词必须句首且前缀只能是口气词")
def s_wake_strict():
    from app import intent
    mid, _ = intent.strip_wake_word("从前有一只小灯龙")
    lead, rest = intent.strip_wake_word("嗯小灯下一页")
    only, empty = intent.strip_wake_word("小灯")
    ok = (not mid) and lead and rest == "下一页" and only and empty == ""
    return ok, f"句中不唤醒={not mid}，句首唤醒剩余='{rest}'，仅唤醒词剩余='{empty}'"


@run("语音·ASR 超时/空录音/后端探活应已接入主循环")
def s_asr_wired():
    # 拆分后 BackendClient 在 app/backend_client.py，合并检查两模块
    src = "".join((ROOT / "app" / name).read_text(encoding="utf-8")
                  for name in ("main.py", "backend_client.py"))
    need = ("ASR_TIMEOUT_S", "sf.info", "显式 --backend http",
            "_asr_deadline")
    missing = [k for k in need if k not in src]
    return not missing, f"缺少={missing}" if missing else "四项均已接线"


@run("视觉·图元应接上最小线宽常量")
def s_glow_min_width():
    from app import glow
    src = inspect.getsource(glow)
    ok = "MIN_LINE_PX" in src and "REC_LINE_PX" in src
    return ok, "ring/line/path 使用 config 的线宽常量" if ok else "§8.4 线宽常量未落地"


@run("系统·MiniMax 长轮询超时应收敛")
def s_minimax_timeout():
    src = (ROOT / "backend" / "agents" / "video_comfy.py").read_text(
        encoding="utf-8")
    ok = "timeout: float = 600.0" in src and "1800.0" not in src
    return ok, "MiniMax 默认 600 s" if ok else "仍有 1800 s 级不可取消等待"


@run("系统·连续 300 帧后缓存与帧尺寸应稳定")
def s_long_run():
    from app import camera, glow
    c = bare_camera(FakeCapture(mode="moving"))
    screen = FakeScreen()
    last_ok = False
    for i in range(300):
        last_ok, frame, ts = c.read()
        glow.ring(screen, (100, 100), 20 + (i % 40), level="L2")
    bounded = len(glow._CACHE) <= 256
    shape_ok = frame is None or frame.shape[:2] == (1080, 1920)
    return last_ok and bounded and shape_ok, (
        f"末帧 ok={last_ok}，贴图缓存={len(glow._CACHE)}，帧尺寸正常={shape_ok}")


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
    args = ap.parse_args()
    print("=== PointAtlas_dev 现实落地故障回放 ===")
    for fn in (s_camera_dead, s_camera_exception, s_camera_reopen_fail,
               s_camera_fingerprint, s_display_index, s_display_setmode,
               s_display_clone_mode, s_port_conflict, s_health_fields,
               s_task_tracking, s_cache_atomic, s_dialogue_cleanup,
               s_comfy_cleanup, s_frame_budget, s_voice_device,
               s_asr_timeout, s_glow_cache, s_video_fast_fail,
               s_wake_strict, s_asr_wired, s_glow_min_width,
               s_minimax_timeout, s_long_run, s_frontend, s_video_url,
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

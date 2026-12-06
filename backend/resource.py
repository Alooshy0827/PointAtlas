"""显存 / 内存 / GPU 编排：互斥、按需启动、空闲回收。

为什么需要这一层（实测数据）：
  - RTX 5060 Ti 16 GB / 32 GB RAM；
  - CosyVoice2 ≈ 4.5 GB 显存，FunASR ≈ 1.5 GB；
  - Wan2.2 想跑起来要 ≈ 10 GB 显存 + 十几 GB 内存；
  - MiniMax H3 的 UNET 15.2 GB + 文本编码器 14.9 GB，加载期几乎吃满 32 GB 内存。
  两者同时驻留一定 OOM，所以「本地 torch 模型」与「ComfyUI」必须互斥。

策略：
  1. 同一时刻只允许一类 GPU 重负载：torch（TTS/ASR）或 comfy（Wan/MiniMax）；
  2. 要出视频：先卸载 torch 模型 → 查预算 → 必要时拉起 ComfyUI；
  3. 视频结束：ComfyUI 空转超过 VIDEO_COMFY_IDLE_S 自动关闭，把显存/内存还给 TTS；
  4. 基本交互优先：TTS/ASR/VLM/LLM 到来时先中断 PointAtlas 自己的 ComfyUI 作业，
     等其释放 GPU 后执行；只有无法及时让路才抛 ResourceBusy 走既有降级；
  5. 预算门控：显存不够直接拒绝本地路线（必 OOM），内存低于硬底线也拒绝；
     内存只是「偏紧」时放行并在日志里提示，让 ComfyUI 用 pagefile 硬撑——
     实测 Wan 在只余 15 GB 可用内存时也能跑完，卡死在内存上反而误伤。

环境变量见 README §5.5 与 .env.example。
本模块只在真正调用时才 import torch，可离线 import / 单测。
"""

from __future__ import annotations

import ctypes
import gc
import os
import shlex
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "data" / "logs"

COMFY_DIR = Path(os.getenv(
    "COMFYUI_DIR", r"D:\ComfyUI\ComfyUI_windows_portable\ComfyUI"))
COMFY_PORTABLE = COMFY_DIR.parent
COMFY_URL = os.getenv("COMFYUI_URL", "http://127.0.0.1:8188")


def autostart_enabled() -> bool:
    """按调用时读取，便于单测/热改环境变量。"""
    return os.getenv("VIDEO_COMFY_AUTOSTART", "1").strip().lower() not in (
        "0", "false", "no", "off")


COMFY_IDLE_S = float(os.getenv("VIDEO_COMFY_IDLE_S", "600"))
COMFY_START_TIMEOUT_S = float(os.getenv("VIDEO_COMFY_START_TIMEOUT_S", "180"))
COMFY_ARGS = os.getenv(
    "VIDEO_COMFY_ARGS",
    "--windows-standalone-build --lowvram --force-fp16 --reserve-vram 8")

INTERACTIVE_WAIT_S = float(os.getenv("RESOURCE_INTERACTIVE_WAIT_S", "3"))
VIDEO_WAIT_S = float(os.getenv("RESOURCE_VIDEO_WAIT_S", "900"))

# ⚠️ 估算值：卡上「还起得来」的显存底线，不是权重体积。
# ComfyUI 的低显存模式会把权重按层搬运，所以 MiniMax 15 GB 权重在 12 GB 空闲
# 上也能跑完（实测）。门槛宁可松一点：真 OOM 会被 router catch 后降级，
# 而门槛太紧会把本来能跑通的本地路线误杀。
# 实测后请改环境变量（VIDEO_VRAM_NEED_WAN_GB 等），不要改代码。
VRAM_NEED_GB = {
    "wan": float(os.getenv("VIDEO_VRAM_NEED_WAN_GB", "8.5")),
    "wan14": float(os.getenv("VIDEO_VRAM_NEED_WAN14_GB", "11.0")),
    "minimax": float(os.getenv("VIDEO_VRAM_NEED_MINIMAX_GB", "11.5")),
}
RAM_NEED_GB = {
    "wan": float(os.getenv("VIDEO_RAM_NEED_WAN_GB", "16.0")),
    "wan14": float(os.getenv("VIDEO_RAM_NEED_WAN14_GB", "20.0")),
    "minimax": float(os.getenv("VIDEO_RAM_NEED_MINIMAX_GB", "27.0")),
}
VRAM_RESERVE_GB = float(os.getenv("RESOURCE_VRAM_RESERVE_GB", "0.8"))
# 内存硬底线：低于这个值连启动都会失败，直接拒绝
RAM_MIN_GB = float(os.getenv("RESOURCE_RAM_MIN_GB", "6.0"))
# CosyVoice2 常驻约 4.5 GB；低于这个空闲量就先请 ComfyUI 让路
TORCH_VRAM_GB = float(os.getenv("RESOURCE_TORCH_VRAM_GB", "5.0"))


class ResourceBusy(RuntimeError):
    """GPU 正被另一类任务占用，或预算不足。"""


class ComfyUnavailable(RuntimeError):
    """ComfyUI 没起、也起不来。"""


# ---------- 硬件快照 ----------

class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def ram_gb() -> dict | None:
    """物理内存总量/可用量（GB）。不依赖 psutil。"""
    try:
        if os.name == "nt":
            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(stat)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return None
            return {"total_gb": stat.ullTotalPhys / 2**30,
                    "avail_gb": stat.ullAvailPhys / 2**30}
        import psutil  # 非 Windows 才尝试
        vm = psutil.virtual_memory()
        return {"total_gb": vm.total / 2**30, "avail_gb": vm.available / 2**30}
    except Exception:
        return None


def vram_gb() -> dict | None:
    """显存总量/空闲（GB）。没装 torch 或没 GPU 时返回 None。"""
    try:
        import torch
        if not torch.cuda.is_available():
            return None
        free, total = torch.cuda.mem_get_info()
        return {"free_gb": free / 2**30, "total_gb": total / 2**30,
                "allocated_gb": torch.cuda.memory_allocated() / 2**30}
    except Exception:
        return None


def snapshot() -> dict:
    return {"vram": vram_gb(), "ram": ram_gb(), "owner": _owner(),
            "comfy": COMFY.status(), "torch_models": _torch_loaded()}


# ---------- 互斥租约 ----------

_lock = threading.RLock()   # 同一线程可重入，避免视频流程里嵌套取租约自锁
_owner_name: str | None = None
_depth = 0


def _owner() -> str | None:
    return _owner_name


def comfy_busy() -> bool:
    """ComfyUI 正在生成视频、独占本地 GPU。

    Ollama 的 VLM/LLM 请求靠这一层避开：视频生成期间任何本地模型调用都会
    把模型重新加载进显存，与 Wan/MiniMax 抢卡导致 OOM。调用方据此快速降级
    （云端兜底或固定话术），而不是让 Ollama 慢慢把模型搬回显存。
    """
    return _owner_name == "comfy"


def preempt_video_for_interactive(timeout: float | None = None) -> None:
    """基本交互到来时，让 PointAtlas 自己的视频任务立即让路。

    ComfyUI 收到中断后会退出生成并释放 ``gpu_lease('comfy')``；这里只等待
    短窗口，绝不把语音/VLM 排队到整段视频结束。无法及时让路仍抛 ResourceBusy，
    由调用方走既有降级，但不会再主动把 Ollama 搬进显存造成 OOM。
    """
    if _owner_name != "comfy":
        return
    wait = INTERACTIVE_WAIT_S if timeout is None else max(0.0, timeout)
    try:
        COMFY.interrupt()
    except Exception as exc:                 # noqa: BLE001
        print(f"[resource] 视频让路请求失败：{exc}")
    deadline = time.time() + wait
    while _owner_name == "comfy" and time.time() < deadline:
        time.sleep(0.05)
    if _owner_name == "comfy":
        raise ResourceBusy(f"视频任务未能在 {wait:.1f}s 内为基本交互让路")
    print("[resource] 视频已让路，优先执行基本交互")


def _torch_loaded() -> list[str]:
    """已加载的 torch 模型。只看 sys.modules：为查状态去 import 会白等 4 s。"""
    import sys
    names = []
    for name in ("tts", "asr"):
        mod = sys.modules.get(f"backend.agents.{name}")
        if mod is not None and getattr(mod, "_model", None) is not None:
            names.append(name)
    return names


def _release_comfy_for_torch():
    """TTS/ASR 要进来：显存不够就关掉 ComfyUI，够就留着省一次 8s 冷启动。

    刚启动的 ComfyUI 壳子只占 1~2 GB，留着；刚跑完 Wan 的会占 10 GB 以上，
    这时候 16 GB 卡剩不下 5 GB 给 CosyVoice，必须关。
    """
    if not COMFY.proc or COMFY.busy > 0:
        return
    v = vram_gb()
    if v is not None and v["free_gb"] < TORCH_VRAM_GB:
        COMFY.stop_if_idle(force=True)
    else:
        COMFY.stop_if_idle()


@contextmanager
def gpu_lease(kind: str, timeout: float | None = None):
    """占用 GPU：kind = "torch" | "comfy"。

    torch：显存不够就先关掉自己拉起的 ComfyUI（外部起的进程不动）；
    comfy：先卸载 torch 模型 + 清空显存缓存，再启动（或复用）ComfyUI。
    """
    global _owner_name, _depth
    wait = INTERACTIVE_WAIT_S if timeout is None else timeout
    if kind == "torch":
        preempt_video_for_interactive(timeout=wait)
    if not _lock.acquire(timeout=max(0.05, wait)):
        raise ResourceBusy(f"GPU 正被 {_owner_name or '其他任务'} 占用，等待 {wait:.1f}s 超时")
    try:
        if _owner_name == kind:      # 同一线程重入：只记账，不重复切换
            _depth += 1
            try:
                yield
            finally:
                _depth -= 1
            return
        _owner_name = kind
        _depth = 1
        if kind == "torch":
            _release_comfy_for_torch()
        elif kind == "comfy":
            unload_torch_models()
        try:
            yield
        finally:
            _owner_name = None
            _depth = 0
    finally:
        _lock.release()


def unload_torch_models() -> list[str]:
    """卸载 CosyVoice / FunASR，把显存与内存让给 ComfyUI。"""
    freed = []
    try:
        from backend.agents import asr, tts
    except Exception:
        return freed
    for name, mod in (("tts", tts), ("asr", asr)):
        if getattr(mod, "_model", None) is not None:
            try:
                mod.unload()
                freed.append(name)
            except Exception as exc:
                print(f"[resource] {name} 卸载失败：{exc}")
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass
    if freed:
        print(f"[resource] 已卸载：{', '.join(freed)}")
    return freed


# ---------- ComfyUI 生命周期 ----------

class ComfySupervisor:
    """按需拉起 ComfyUI，空转自动关闭。

    只管理「自己拉起的」进程：如果 ComfyUI 是用户手动开的，不自动关。
    """

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.started_at = 0.0
        self.last_used = 0.0
        self.busy = 0
        self._stop = threading.Event()
        self._watchdog: threading.Thread | None = None
        self._log_path: Path | None = None

    # --- 状态 ---
    def running(self, timeout: float = 1.0) -> bool:
        try:
            import httpx
            return httpx.get(f"{COMFY_URL}/system_stats", timeout=timeout).status_code == 200
        except Exception:
            return False

    def status(self) -> dict:
        return {
            "running": self.running(timeout=0.6),
            "managed": self.proc is not None and self.proc.poll() is None,
            "pid": self.proc.pid if self.proc and self.proc.poll() is None else None,
            "idle_s": round(time.time() - self.last_used, 1) if self.last_used else None,
            "autostart": autostart_enabled(),
            "url": COMFY_URL,
        }

    # --- 启动 / 关闭 ---
    def _build_cmd(self) -> list[str]:
        exe = COMFY_PORTABLE / "python_embeded" / "python.exe"
        main = COMFY_DIR / "main.py"
        if not exe.exists():
            raise ComfyUnavailable(f"找不到 ComfyUI 解释器：{exe}")
        if not main.exists():
            raise ComfyUnavailable(f"找不到 ComfyUI 入口：{main}")
        return [str(exe), "-s", str(main)] + shlex.split(COMFY_ARGS)

    def start(self, wait_s: float | None = None) -> dict:
        if self.running():
            self.last_used = time.time()
            return self.status()
        # 上次启动后进程已退出、句柄却没清：先回收，避免再 Popen 一个
        # ComfyUI 双开抢显存（现场 OOM 后最常见的残留状态）。
        if self.proc is not None and self.proc.poll() is not None:
            print(f"[resource] 清理已退出的 ComfyUI 进程"
                  f"（code={self.proc.returncode}）")
            self.proc = None
        if not autostart_enabled():
            raise ComfyUnavailable("ComfyUI 未启动，且 VIDEO_COMFY_AUTOSTART=0")

        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self._log_path = LOG_DIR / "comfyui.log"
        log = open(self._log_path, "ab")
        cmd = self._build_cmd()
        print(f"[resource] 启动 ComfyUI：{' '.join(cmd)}")
        self.proc = subprocess.Popen(
            cmd, cwd=str(COMFY_PORTABLE), stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT,
        )
        log.close()
        self.started_at = self.last_used = time.time()

        deadline = time.time() + (wait_s or COMFY_START_TIMEOUT_S)
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise ComfyUnavailable(
                    f"ComfyUI 启动即退出（code={self.proc.returncode}），"
                    f"看 {self._log_path}")
            if self.running(timeout=1.0):
                print(f"[resource] ComfyUI 就绪，用时 {time.time() - self.started_at:.0f}s")
                self._ensure_watchdog()
                return self.status()
            time.sleep(1.0)
        self.stop()
        raise ComfyUnavailable(f"ComfyUI 启动超时（>{int(wait_s or COMFY_START_TIMEOUT_S)}s）")

    def interrupt(self) -> bool:
        """中断本进程正在执行的 ComfyUI 作业，不操作其他用户的作业。"""
        if self.busy <= 0:
            return False
        import httpx
        r = httpx.post(f"{COMFY_URL}/interrupt", timeout=3.0)
        r.raise_for_status()
        self.touch()
        print("[resource] 基本交互到达：已中断当前视频生成")
        return True

    def stop(self) -> bool:
        """只关自己拉起的进程。返回是否真的关了。"""
        if not self.proc:
            return False
        if self.busy > 0:
            return False
        p, self.proc = self.proc, None
        try:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=10)
            print("[resource] ComfyUI 已关闭")
            return True
        except Exception as exc:
            print(f"[resource] 关闭 ComfyUI 失败：{exc}")
            return False

    def stop_if_idle(self, force: bool = False) -> bool:
        if not self.proc or self.busy > 0:
            return False
        idle = time.time() - self.last_used
        if force or idle > COMFY_IDLE_S:
            return self.stop()
        return False

    def _ensure_watchdog(self):
        if self._watchdog and self._watchdog.is_alive():
            return
        self._stop.clear()

        def loop():
            while not self._stop.is_set():
                time.sleep(10)
                try:
                    self.stop_if_idle()
                except Exception:
                    pass

        self._watchdog = threading.Thread(target=loop, name="comfy-watchdog", daemon=True)
        self._watchdog.start()

    def touch(self):
        self.last_used = time.time()


COMFY = ComfySupervisor()


@contextmanager
def comfy_job():
    """标记一段真实的 ComfyUI 生成任务，防止空转看门狗误杀长采样。

    ensure_comfy() 只保护启动过程；14B 竖屏等任务可能超过 COMFY_IDLE_S，
    因此采样/下载期间也必须保持 busy，直到结果落盘。
    """
    COMFY.busy += 1
    COMFY.touch()
    try:
        yield
    finally:
        COMFY.busy -= 1
        COMFY.touch()

# 退出时回收自己拉起的 ComfyUI：否则残留进程占着 10+ GB 显存，
# 下次启动时预算门控会把所有本地视频判为跑不动。
import atexit as _atexit
_atexit.register(COMFY.stop)


def ensure_comfy(model: str) -> dict:
    """在已持有 comfy 租约的前提下调用：查预算 → 启动/复用。"""
    v = vram_gb()
    r = ram_gb()
    need_v = VRAM_NEED_GB.get(model, 12.0) + VRAM_RESERVE_GB
    need_r = RAM_NEED_GB.get(model, 18.0)
    if v and v["free_gb"] < need_v:
        raise ResourceBusy(
            f"显存不足：空闲 {v['free_gb']:.1f} GB < 需要 {need_v:.1f} GB（{model}）")
    if r and r["avail_gb"] < RAM_MIN_GB:
        raise ResourceBusy(
            f"内存不足：可用 {r['avail_gb']:.1f} GB < 底线 {RAM_MIN_GB:.1f} GB（{model}）")
    if r and r["avail_gb"] < need_r:
        print(f"[resource] 内存偏紧：可用 {r['avail_gb']:.1f} GB < 建议 "
              f"{need_r:.1f} GB（{model}），将依赖 pagefile 硬撑")

    COMFY.busy += 1
    try:
        st = COMFY.start()
        COMFY.touch()
        return st
    finally:
        COMFY.busy -= 1
        COMFY.touch()


def budget_report() -> dict:
    v, r = vram_gb(), ram_gb()
    out = {"vram": v, "ram": r, "need": {}}
    for name in VRAM_NEED_GB:
        reason = None
        if v and v["free_gb"] < VRAM_NEED_GB[name] + VRAM_RESERVE_GB:
            reason = "vram"
        elif r and r["avail_gb"] < RAM_MIN_GB:
            reason = "ram"
        out["need"][name] = {
            "ok": reason is None, "blocked_by": reason,
            "tight_ram": bool(r and r["avail_gb"] < RAM_NEED_GB[name]),
            "vram_gb": VRAM_NEED_GB[name], "ram_gb": RAM_NEED_GB[name],
        }
    return out

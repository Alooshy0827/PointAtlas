"""能力层客户端与探索态视频播放（2026-11-14 自 app/main.py 拆出，代码未改动）。

BackendClient：投影端访问能力层的唯一通道——优先 HTTP（127.0.0.1:8000），
服务没起时回退 direct（同解释器 import backend.scheduler），仍保持单解释器。
VideoPlayer：探索态视频的逐帧读取（含暂停/循环/letterbox 适配）。
"""
from __future__ import annotations

import asyncio
import dataclasses
import os
import re
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pygame

from . import config as C


# ============================================================
# 能力层客户端
# ============================================================

def _jsonable(obj):
    if dataclasses.is_dataclass(obj):
        return dataclasses.asdict(obj)
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, np.generic):
        return obj.item()
    return obj


class BackendClient:
    """优先 HTTP，回退 direct（同解释器直接 import backend）。"""

    def __init__(self, mode: str = "auto"):
        self.mode = "off"
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self.scheduler = None
        self._httpx = None

        if mode == "off":
            return
        if mode in ("auto", "http"):
            # 后端冷启动常 >1.5 s：auto 重试 3 次；显式 http 连不上就明确
            # 报错退出，绝不静默留在 off（现场会误以为连着能力层）。
            attempts = 3 if mode == "auto" else 1
            for attempt in range(attempts):
                try:
                    import httpx
                    r = httpx.get(f"{C.BACKEND_URL}/api/health", timeout=1.5)
                    if r.status_code == 200:
                        self.mode = "http"
                        self._httpx = httpx
                        print(f"[backend] HTTP {C.BACKEND_URL}")
                        return
                except Exception:
                    pass
                if attempt + 1 < attempts:
                    time.sleep(1.0)
            if mode == "http":
                msg = (f"[backend] 显式 --backend http 连不上 {C.BACKEND_URL}："
                       "请先运行 run_web.py，或改用 --backend auto/direct/off")
                print(msg)
                raise RuntimeError(msg)
        if mode in ("auto", "direct"):
            try:
                from backend.scheduler import Scheduler
                self.scheduler = Scheduler()
                self._loop = asyncio.new_event_loop()
                self._loop_thread = threading.Thread(
                    target=self._loop.run_forever, daemon=True,
                    name="backend-loop")
                self._loop_thread.start()
                self.mode = "direct"
                print("[backend] direct（同进程 import backend.scheduler）")
            except Exception as exc:
                print(f"[backend] direct 不可用：{exc}")
        if self.mode == "off":
            print("[backend] 未连接能力层：只跑光效与状态机")

    # --- 底层 ---
    def _run(self, coro):
        assert self._loop is not None
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=C.BACKEND_TIMEOUT_S)

    def _post(self, path: str, timeout: float | None = None, **kwargs):
        return self._httpx.post(f"{C.BACKEND_URL}{path}",
                                timeout=timeout or C.BACKEND_TIMEOUT_S,
                                **kwargs)

    def _get(self, path: str):
        return self._httpx.get(f"{C.BACKEND_URL}{path}", timeout=10.0)

    def fetch_audio(self, url: str, key: str) -> str | None:
        """公开版下载：把后端任意音频 URL 落到本地临时目录。

        家长批注用（/api/annotation_audio/...）；与故事音频共用同一条下载路径，
        所以 HTTP 模式与同机模式的表现一致。
        """
        return self._fetch_audio(url, key)

    def telemetry(self, event: str, latency_ms: float = 0.0,
                  turn_id: str = "", trace_id: str = "",
                  language: str = "") -> None:
        """上报端到端耗时事件（后台线程，绝不阻塞渲染主循环）。

        "交互延迟最低"是硬约束，但在此之前这条链路**从未被端到端测量**：
        后端只知道自己那段的 timing，孩子实际等多久没人知道。
        每次上报一个独立短线程，失败静默——埋点坏了不能影响阅读。
        """
        def _send():
            try:
                self._post("/api/telemetry", timeout=3.0, data={
                    "session_id": "projector",
                    "event": event,
                    "turn_id": turn_id,
                    "trace_id": trace_id,
                    "latency_ms": round(float(latency_ms), 1),
                    "language": language,
                })
            except Exception:                   # noqa: BLE001
                pass                            # 埋点失败不影响任何主流程
        threading.Thread(target=_send, daemon=True).start()

    def _fetch_audio(self, url: str, page_id: str) -> str | None:
        """把 /outputs/xxx.wav 下载成本地文件。

        voice.play 只认本地路径（soundfile 不读 http），而 /api/status 返回的是
        浏览器可用的相对 URL，所以 HTTP 模式必须先落盘。
        """
        full = url if url.startswith("http") else f"{C.BACKEND_URL}{url}"
        # page_id 来自后端 JSON，拼路径前先收窄字符集，避免异常值带 ../ 逃出目录。
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(page_id))[:64] or "audio"
        safe = re.sub(r"\.{2,}", "_", safe)
        dest = Path(tempfile.gettempdir()) / "pointatlas_audio" / f"{safe}.wav"
        tmp = dest.with_name(f"{dest.name}.{threading.get_ident()}.part")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            # 同一页可能被重复请求（重讲/重连），直接写 dest 会让两个下载互相
            # 截断；写独立 tmp，完成后原子替换。
            with self._httpx.stream("GET", full, timeout=30.0) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_bytes():
                        f.write(chunk)
            if tmp.stat().st_size <= 0:
                raise RuntimeError("音频下载为空")
            for attempt in range(6):
                try:
                    os.replace(tmp, dest)
                    return str(dest)
                except PermissionError:
                    # 播放端可能仍持有旧文件句柄；稍等重试，实在换不掉就用
                    # 同页已有的完整音频（内容相同），不要让孩子没声音。
                    if attempt == 5:
                        if dest.exists() and dest.stat().st_size > 0:
                            return str(dest)
                        raise
                    time.sleep(0.025)
        except Exception as exc:
            print(f"[backend] 音频下载失败：{exc}")
            return None
        finally:
            tmp.unlink(missing_ok=True)

    # --- 业务 ---
    def live_update(self, payload: dict) -> bool:
        """把投影端当前状态写到能力层小黑板，供网页端跟随。

        不阻塞主循环太久：超时 2 s，失败静默（网页端会按 stale 回落）。
        """
        if self.mode == "http":
            try:
                r = self._httpx.post(f"{C.BACKEND_URL}/api/live",
                                     json=payload, timeout=2.0)
                return r.status_code == 200
            except Exception:                       # noqa: BLE001
                return False
        if self.mode == "direct":
            try:
                from backend import live
                live.publish(payload)
                return True
            except Exception:                       # noqa: BLE001
                return False
        return False

    def process_page_full(self, image_path: Path, book_id: str = "") -> dict:
        """上传书页，等音频生成完再返回（视频不等）。

        book_id 是投影端的一次阅读会话标识：能力层用它隔离本书前情/固定
        角色。为空时能力层才回落"最近一本书 + 页面文字匹配书名"的猜测，
        现场实测这个猜测会把别的书（小红帽/兔子）串进当前页。

        边界统一为 Path：投影端快照返回 str（JSON 友好），客户端不得假设
        调用方一定传 Path，否则真实 HTTP 上传会在 image_path.name 处
        AttributeError（本地假后端接受任意字符串，测试发现不了）。
        """
        image_path = Path(image_path)
        if self.mode == "http":
            with open(image_path, "rb") as f:
                form = {"book_id": book_id} if book_id else None
                r = self._post("/api/page",
                               files={"image": (image_path.name, f, "image/jpeg")},
                               data=form)
            r.raise_for_status()
            res = r.json()
            page_id = res["page_id"]
            deadline = time.time() + C.BACKEND_TIMEOUT_S
            while time.time() < deadline:
                st = self._get(f"/api/status/{page_id}").json()
                if st.get("audio_ready"):
                    res["audio_path"] = (
                        self._fetch_audio(st["audio_path"], page_id)
                        if st.get("audio_path") else None
                    )
                    break
                time.sleep(0.5)
            return res

        if self.mode == "direct":
            from backend.config import OUTPUT_DIR
            res = _jsonable(self._run(
                self.scheduler.process_page(image_path, book_id=book_id)))
            page_id = res["page_id"]
            audio = Path(OUTPUT_DIR) / f"{page_id}.wav"
            deadline = time.time() + C.BACKEND_TIMEOUT_S
            while time.time() < deadline and not audio.exists():
                time.sleep(0.4)
            res["audio_path"] = str(audio) if audio.exists() else None
            return res

        raise RuntimeError("能力层未连接")

    def touch(self, page_id: str, u: float, v: float,
              name: str | None = None, voice: str = "") -> dict | None:
        if self.mode == "http":
            data = {"page_id": page_id, "x": u, "y": v}
            if name:
                data["name"] = name
            if voice:
                data["voice"] = voice
            r = self._post("/api/touch", data=data)
            r.raise_for_status()
            return r.json()
        if self.mode == "direct":
            return _jsonable(self._run(
                self.scheduler.touch_recognize(page_id, u, v, name=name,
                                               voice=voice or None)))
        return None

    def qa(self, audio_path: Path, page_id: str,
           character: str = "", voice: str = "") -> dict | None:
        if self.mode == "http":
            data = {"page_id": page_id}
            if character:
                data["character"] = character
            if voice:
                data["voice"] = voice
            with open(audio_path, "rb") as f:
                r = self._post("/api/qa",
                               files={"audio": (audio_path.name, f, "audio/wav")},
                               data=data)
            r.raise_for_status()
            return r.json()
        if self.mode == "direct":
            return _jsonable(self._run(
                self.scheduler.voice_qa(audio_path, page_id,
                                        character=character, voice=voice)))
        return None

    def co_read(self, page_id: str, turn: int = 0, text: str = "") -> dict:
        """对话式阅读：不带 text 取下一句 CROWD 提问，带 text 取 PEER 应答。

        纯规则接口（零 LLM），所以超时给得比 qa 短——真慢只可能是网络。
        """
        data = {"page_id": page_id, "session_id": "projector",
                "turn": str(int(turn))}
        if text:
            data["text"] = text
        try:
            r = self._post("/api/co_read", data=data, timeout=20.0)
            r.raise_for_status()
            return r.json()
        except Exception as exc:                # noqa: BLE001
            print(f"[backend] co_read 失败：{exc}")
            return {}

    def qa_text(self, text: str, asr_token: str, page_id: str,
                language: str = "", character: str = "",
                voice: str = "") -> dict | None:
        """复用 /api/asr 的同一次识别：同一录音只做一次 ASR（C08/O01）。"""
        if self.mode == "http":
            data = {
                "page_id": page_id, "text": text, "asr_token": asr_token,
                "language": language}
            if character:
                data["character"] = character
            if voice:
                data["voice"] = voice
            r = self._post("/api/qa", data=data)
            r.raise_for_status()
            return r.json()
        if self.mode == "direct":
            return _jsonable(self._run(
                self.scheduler.voice_qa_text(
                    text, page_id, asr_token=asr_token, language=language,
                    character=character, voice=voice)))
        return None

    def chat(self, text: str) -> dict | None:
        """陪伴闲聊：复用后端常驻 7B，返回 {answer, audio_path}。"""
        if self.mode == "http":
            r = self._post("/api/chat", data={"text": text})
            r.raise_for_status()
            return r.json()
        if self.mode == "direct":
            return _jsonable(self._run(self.scheduler.companion_chat(text)))
        return None

    def dict_explain(self, char: str) -> str | None:
        """汉字解释：本地字典已有时毫秒级返回，缺失时后端 LLM 生成并落盘。"""
        if not char:
            return None
        if self.mode == "http":
            r = self._post("/api/dict", data={"char": char})
            r.raise_for_status()
            return (r.json() or {}).get("explanation") or None
        if self.mode == "direct":
            res = _jsonable(self._run(self.scheduler.explain_char(char))) or {}
            return res.get("explanation") or None
        return None

    def recall(self, page_id: str = "") -> dict | None:
        """读后回顾：讲刚才读过的几页（本地轨迹，无 GPU/LLM）。"""
        if self.mode == "http":
            r = self._post("/api/recall", data={"page_id": page_id})
            r.raise_for_status()
            return r.json()
        if self.mode == "direct":
            return _jsonable(self._run(self.scheduler.recall(page_id)))
        return None

    def transcribe(self, audio_path: Path) -> dict | None:
        """只识别不回答：语音指令先走这里，避免为了一句"下一页"跑 LLM+TTS。"""
        if self.mode == "http":
            with open(audio_path, "rb") as f:
                r = self._post("/api/asr",
                               files={"audio": (audio_path.name, f, "audio/wav")})
            r.raise_for_status()
            return r.json()
        if self.mode == "direct":
            return _jsonable(self._run(self.scheduler.transcribe(audio_path)))
        return None
    def say(self, text: str) -> str | None:
        """短句 TTS。失败返回 None，不阻塞主循环。"""
        if not text:
            return None
        if self.mode == "http":
            try:
                r = self._post("/api/tts", data={"text": text})
                r.raise_for_status()
                return r.json().get("audio_path")
            except Exception as exc:
                print(f"[backend] TTS 失败：{exc}")
                return None
        if self.mode == "direct":
            try:
                from backend.config import OUTPUT_DIR
                from backend.agents import speech
                out = Path(OUTPUT_DIR) / f"say_{int(time.time()*1000)}.wav"
                speech.speak_to_file(text, out)   # 短句会自动走 CPU，几十毫秒
                return str(out)
            except Exception as exc:
                print(f"[backend] TTS 失败：{exc}")
                return None
        return None

    def set_tts_speed(self, speed: float) -> float | None:
        """把语速总闸设到能力层（后续故事/答问/短句都合成为这个语速）。

        off 模式没有能力层，返回 None；投影端仍记住偏好，接上后再生效。
        """
        if self.mode == "http":
            try:
                # 主循环同步调用：后端卡住不能把投影冻 120 s，3 s 足够本机回包。
                r = self._post("/api/voice/speed", timeout=3.0,
                               data={"speed": speed})
                r.raise_for_status()
                return r.json().get("speed")
            except Exception as exc:
                print(f"[backend] 语速设置失败：{exc}")
                return None
        if self.mode == "direct":
            try:
                from backend.agents import speech
                return speech.set_speed(speed)
            except Exception as exc:
                print(f"[backend] 语速设置失败：{exc}")
                return None
        return None

    def set_max_trial(self, enabled: bool) -> dict | None:
        """开机 Max 试用模式开关（能力层进程级）。

        超时必须短：这是开机主循环里同步调用的，后端卡住不能把投影冻住。
        """
        payload = {"enabled": "true" if enabled else "false"}
        if self.mode == "http":
            try:
                r = self._httpx.post(f"{C.BACKEND_URL}/api/max/trial",
                                     data=payload, timeout=3.0)
                r.raise_for_status()
                return r.json()
            except Exception as exc:
                print(f"[backend] Max 试用模式开关失败：{exc}")
                return None
        if self.mode == "direct":
            try:
                from backend import max_trial
                return max_trial.set_enabled(enabled)
            except Exception as exc:
                print(f"[backend] Max 试用模式开关失败：{exc}")
                return None
        return None

    def scene_video(self, image_path: Path, prompt: str) -> str | None:
        image_path = Path(image_path)
        if self.mode == "http":
            with open(image_path, "rb") as f:
                # 场景视频要等模型出片：Max 试用 wan2.6 实测约 140 s，
                # 不能沿用 120 s 的普通请求超时，否则请求先断、视频白生成。
                r = self._httpx.post(
                    f"{C.BACKEND_URL}/api/scene",
                    files={"image": (image_path.name, f, "image/jpeg")},
                    data={"prompt": prompt},
                    timeout=C.SCENE_VIDEO_TIMEOUT_S)
            r.raise_for_status()
            return r.json().get("video_path")
        if self.mode == "direct":
            from backend.config import OUTPUT_DIR
            from backend.agents import video_router
            out = Path(OUTPUT_DIR) / f"scene_{int(time.time()*1000)}.mp4"
            return video_router.generate_scene_video(image_path, prompt, out)
        return None


# ============================================================
# 视频播放（探索态）
# ============================================================

def fit_letterbox(frame: np.ndarray, size) -> np.ndarray:
    """等比缩放到 size 内、居中补黑边，绝不拉伸变形。

    生成端视频未必精确 16:9（comfy 640×368、minimax 1344×768 都按 16 对齐
    取整），直接 resize 到幅面会把画面横向拉胖。探索态用 BLEND_RGB_ADD 叠加，
    黑边(0,0,0)加到背景上等于透明，所以补黑边不会露出黑框。
    """
    tw, th = int(size[0]), int(size[1])
    h, w = frame.shape[:2]
    scale = min(tw / max(w, 1), th / max(h, 1))
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((th, tw, 3), np.uint8)
    x0, y0 = (tw - nw) // 2, (th - nh) // 2
    canvas[y0:y0 + nh, x0:x0 + nw] = resized
    return canvas


class VideoPlayer:
    def __init__(self):
        self.cap: cv2.VideoCapture | None = None
        self.fps = 24.0
        self.next_t = 0.0
        self.surface = None
        self.size = (C.OUT_W, C.OUT_H)
        self.paused = False            # 语音"暂停/继续"在探索态也要能停住画面

    def load(self, path: str | Path, size=(C.OUT_W, C.OUT_H)) -> bool:
        self.stop()
        cap = cv2.VideoCapture(str(path))
        if not cap.isOpened():
            print(f"[video] 无法打开 {path}")
            return False
        self.cap = cap
        self.fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
        self.size = size
        self.next_t = 0.0
        self.paused = False
        return True

    def stop(self):
        if self.cap is not None:
            self.cap.release()
        self.cap = None
        self.surface = None
        self.paused = False

    def read(self, now: float):
        if self.cap is None or self.paused or now < self.next_t:
            return self.surface
        ok, frame = self.cap.read()
        if not ok:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self.cap.read()
            if not ok:
                self.stop()
                return None
        frame = fit_letterbox(frame, self.size)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        self.surface = pygame.image.frombuffer(rgb.tobytes(), self.size, "RGB")
        self.next_t = now + 1.0 / max(self.fps, 1.0)
        return self.surface

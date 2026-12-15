"""FastAPI 能力层入口。

启动：
    uvicorn backend.main:app --host 127.0.0.1 --port 8000
或：
    python run_web.py

接口：
    GET  /api/health
    GET  /api/features       功能包目录与本机开关
    POST /api/features       切换一个功能包
    GET  /api/live           投影端实时状态（网页端只读跟随）
    POST /api/live           投影端上报当前状态/页
    POST /api/page           上传书页图，多 Agent 建档案（TTS 后台生成）
    POST /api/page/{id}/video 按需生成该页角色动作视频
    GET  /api/status/{id}    查询音频/视频是否就绪
    POST /api/regen/{id}     清缓存重跑
    POST /api/touch          指物识别（page_id,x,y,name?）
    POST /api/asr            只做语音识别（audio）→ {text,engine}
    POST /api/qa             语音问答（audio,page_id,session_id?）
    GET  /api/session/{id}/history 多模态对话历史（录音/页图/回答/视频）
    POST /api/tts            短句合成（text）
    POST /api/tts/stream     分句流式合成（text,language）→ NDJSON 逐句音频
    GET  /api/providers      官方 API/provider/预算/并发状态
    POST /api/scene          探索态图生视频（image,prompt）
    POST /api/max/trial      开机 Max 试用模式开关（enabled）：dpsk 页理解 + 1 条 ≤5s 视频
    POST /api/pinyin         拼音注音（text,layout,per_line?,image?）→ 成图 + 字框
    GET  /api/models         本地/云视频路线诊断
    GET  /api/resources      显存/内存/GPU 占用与各模型预算
"""
import asyncio
import collections
import json
import os
import re
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path, PureWindowsPath

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi import Path as PathParam
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (FileResponse, PlainTextResponse, Response,
                               StreamingResponse)
from fastapi.staticfiles import StaticFiles

from backend import features
from backend.config import (BOOKS_DIR, OUTPUT_DIR, CHILD_AGE,
                            INTERACT_MAX_ANSWER_CHARS)
from backend.scheduler import AI_NOTICE, Scheduler
from backend.agents import content_safety, dialogue

try:
    VERSION = (Path(__file__).resolve().parents[1] / "VERSION").read_text(
        encoding="utf-8").strip()
except OSError:
    VERSION = "0"


def _warm_cpu_engines():
    """后台预热 CPU 语音模型（约 2 s），第一声问候不用等加载。

    只预热 CPU 侧：GPU 的 CosyVoice/FunASR 要 6 GB 显存，等真要朗读正文时再上。
    """
    def _run():
        for mod in ("tts_cpu", "asr_cpu"):
            try:
                __import__(f"backend.agents.{mod}", fromlist=["load"]).load()
            except Exception as exc:
                print(f"[warm] {mod} 跳过：{exc}")
        # 角色活化：第二个音色（男声 chaowen）首用要付 1.2 s 加载。演示现场
        # 孩子指到角色的第一句不能卡在加载上，所以在启动线程里一并预热。
        # 只在本功能显式开启时才付出这份内存（约 120 MB），默认不占。
        try:
            from backend import config as _bc
            if _bc.CHARACTER_VOICE:
                from backend.agents import tts_cpu
                for vid in tts_cpu.voices():
                    tts_cpu.load("", vid)
                print(f"[warm] 角色音色就绪：{tts_cpu.voices()}")
        except Exception as exc:
            print(f"[warm] 角色音色跳过：{exc}")
        # 页面管线也要用的两样：OCR 引擎与书目索引，首次加载各约 1 s。
        # 在启动线程里先付掉，翻第一页不再等它们。
        try:
            from backend.agents import ocr_text
            if ocr_text.available():
                ocr_text.engine()
        except Exception as exc:
            print(f"[warm] ocr 跳过：{exc}")
        # 等待语：投影端在"提交问答后还没回应"的窗口里播这一句，把静默换成
        # 可听见的"正在处理"。必须在启动时就合成好——等第一次问答再合成，
        # 它自己就成了延迟。
        try:
            from backend import config as _bc2
            if _bc2.QA_FILLER:
                from backend.agents import tts_cpu
                from backend.config import OUTPUT_DIR
                target = Path(OUTPUT_DIR) / "filler_wait.wav"
                if not target.is_file():
                    tts_cpu.synthesize_to_file("我看看哦。", target)
                # 有 Kokoro 时把等待语也升级成高质量版本（后台原子覆盖同路径，
                # 投影端的 URL 不变）。暖存休眠时是 no-op。
                try:
                    from backend.agents import tts_warm
                    tts_warm.note("我看看哦。", str(target))
                except Exception:
                    pass
                print(f"[warm] 等待语就绪：{target}")
        except Exception as exc:
            print(f"[warm] 等待语跳过：{exc}")
        try:
            from backend.agents import book_kb
            book_kb.get_kb().load()
        except Exception as exc:
            print(f"[warm] book_kb 跳过：{exc}")

    threading.Thread(target=_run, daemon=True, name="warm-cpu-engines").start()


@asynccontextmanager
async def lifespan(_app):
    _warm_cpu_engines()
    yield


class _BodyTooLarge(Exception):
    """请求体累计字节超限（内部信号，不是 HTTP 异常）。"""


class LimitBodySizeMiddleware:
    """ASGI 层限制请求体总字节数，堵住传输阶段的磁盘写满。

    Starlette 会先把 multipart 请求体落盘（>1 MB 进临时文件）再进路由，
    路由里 file.read(MAX+1) 只挡住内存峰值，挡不住一个超大上传在到达路由
    前就把磁盘写满。这里在 receive 通道上累计字节：Content-Length 已知时
    快速拒绝（浏览器/curl 上传都带它），未知时分块累计、超限即中断回 413。
    """

    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes
        self.pdf_bytes = MAX_PDF_REQUEST_BYTES

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = (self.pdf_bytes
                 if scope.get("path") == "/api/books/import"
                 else self.max_bytes)
        cl = dict(scope.get("headers", [])).get(b"content-length")
        if cl is not None:
            try:
                if int(cl) > limit:
                    await PlainTextResponse("请求体过大", status_code=413)(
                        scope, receive, send)
                    return
            except (ValueError, TypeError):
                pass
        state = {"received": 0, "too_large": False, "started": False}

        async def limited_receive():
            msg = await receive()
            if msg["type"] == "http.request":
                state["received"] += len(msg.get("body", b""))
                if state["received"] > limit:
                    state["too_large"] = True
                    raise _BodyTooLarge
            return msg

        async def guarded_send(message):
            if message["type"] == "http.response.start":
                state["started"] = True
                if state["too_large"]:
                    message = {**message, "status": 413}
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except _BodyTooLarge:
            if not state["started"]:
                await PlainTextResponse("请求体过大", status_code=413)(
                    scope, receive, send)


app = FastAPI(title="指间万象 PointAtlas · 知乎黑客松 S3", version="2.0", lifespan=lifespan)


def _require_feature(pack_id: str, label: str) -> None:
    """功能包关闭时，相关重资源接口返回 403，而不是偷偷继续跑。"""
    if not features.is_enabled(pack_id):
        raise HTTPException(
            403, f"{label}已关闭：请在网页“功能包”里开启对应功能包")


# ---- 最近请求耗时环形缓冲（诊断面板用） ----
# 只记技术字段：方法、路径、耗时、状态码。不记请求体，儿童语音/原文不会进这里。
_STARTED = time.time()
_RECENT: "collections.deque[dict]" = collections.deque(maxlen=120)
# 端到端首声（孩子实际等多久）。由投影端在真正出声时上报，后端只做汇总。
# 这是"交互延迟最低"这条约束唯一的真凭据——后端自己的 timing 不包含
# 音频落盘、播放启动、分段取首段。
_TFA: "collections.deque[dict]" = collections.deque(maxlen=80)


@app.middleware("http")
async def _record_timing(request, call_next):
    t0 = time.perf_counter()
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/api/") and path != "/api/debug":
        _RECENT.append({
            "t": round(time.time(), 1),
            "method": request.method,
            "path": path,
            "ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "status": response.status_code,
        })
    return response

# 网页由本服务同源托管，平板经局域网打开也是同源，不需要放开 "*"。
# "*" 会让任意网页读取 /api/session（儿童录音/页图）。需要额外来源时用
# POINTATLAS_CORS_ORIGINS 逗号分隔显式添加。
_cors_origins = [o.strip() for o in (
    os.getenv("POINTATLAS_CORS_ORIGINS")
    or "http://127.0.0.1:8000,http://localhost:8000").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
class _SafeOutputs(StaticFiles):
    """`/outputs` 只公开已发布成品；staging/拒绝片即使猜中路径也 404（R04）。

    根目录的旧视频没有 `.published.json` 也不再直链可播，必须先走补检。
    """

    async def get_response(self, path: str, scope):
        rel = str(path).replace("\\", "/").lstrip("/")
        parts = rel.split("/")
        if any(p in ("_staging", "_rejected") for p in parts):
            return Response(status_code=404)
        if rel.lower().endswith(".mp4"):
            from backend import media_state, scheduler as _sch
            if not media_state.is_published_video(_sch.OUTPUT_DIR / rel):
                return Response(status_code=404)
        if rel.endswith((".published.json", ".pub.tmp")):
            return Response(status_code=404)
        return await super().get_response(path, scope)


app.mount("/outputs", _SafeOutputs(directory=str(OUTPUT_DIR)), name="outputs")

# 网页/平板 Demo 由能力层同源托管；刘看山三视图放在 frontend/assets/，
# 否则 <img src="assets/..."> 会 404（现场最容易出现「图不见了」）。
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if (FRONTEND_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIR / "assets")),
              name="assets")


@app.get("/")
def index():
    from fastapi.responses import FileResponse
    return FileResponse(str(FRONTEND_DIR / "index.html"))


scheduler = Scheduler()

# C06：交互指代记忆（“这句话/它/刚才那个人”）。按会话+成片隔离，进程内小字典；
# 多 worker 时退化为无记忆，不影响单次回答。
_INTERACT_MEMORY: dict[tuple[str, str], dict] = {}
_INTERACT_LOCK = threading.Lock()


def _interaction_memory(session_id: str, video_id: str) -> dict:
    key = (str(session_id or "web"), str(video_id or ""))
    with _INTERACT_LOCK:
        return _INTERACT_MEMORY.setdefault(key, {})


# page_id 会被拼进缓存/输出文件名（{page_id}.json/.wav），必须杜绝路径穿越。
# 合法 page_id 是 dHash 十六进制或 p1/p2 这类短标识，只允许字母数字与 _-。
PAGE_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
# 上传体积上限：file.read() 会把整份文件读进内存，不设限可被超大上传打爆。
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
# 整本 PDF 是数十 MB（官方 6 本 33–59MB）：单独流式落盘，不走内存读取。
MAX_PDF_BYTES = 220 * 1024 * 1024
# 请求体总量上限：普通接口按图片上限；整本 PDF 导入单独放宽（ASGI 层分流）。
MAX_REQUEST_BYTES = MAX_UPLOAD_BYTES + 4 * 1024 * 1024
MAX_PDF_REQUEST_BYTES = MAX_PDF_BYTES + 4 * 1024 * 1024
app.add_middleware(LimitBodySizeMiddleware, max_bytes=MAX_REQUEST_BYTES)


def _read_upload(file: UploadFile) -> bytes:
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "上传文件过大（上限 20 MB）")
    if not data:
        raise HTTPException(400, "上传文件为空")
    return data


def _save_upload(file: UploadFile, prefix: str) -> Path:
    suffix = Path(file.filename or "upload.jpg").suffix.lower() or ".jpg"
    if suffix not in (".jpg", ".jpeg", ".png", ".webp", ".bmp"):
        suffix = ".jpg"
    path = BOOKS_DIR / f"{prefix}_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}{suffix}"
    path.write_bytes(_read_upload(file))
    return path


def _image_readable(path: Path) -> bool:
    """上传的图片能不能解码。

    坏文件在入口就挡掉，返回 400；否则要等矫正/理解链路跑起来才在
    深处抛 FileNotFoundError，被兜底成 500，前端只会看到"服务器错误"。
    """
    try:
        import cv2
        import numpy as np
        data = np.fromfile(str(path), dtype=np.uint8)
        return cv2.imdecode(data, cv2.IMREAD_COLOR) is not None
    except Exception:                       # noqa: BLE001
        return False


def _save_pdf_upload(file: UploadFile, prefix: str = "book") -> Path:
    """PDF 流式落盘（官方绘本 33–59MB），不一次性读进内存。"""
    suffix = Path(file.filename or "book.pdf").suffix.lower()
    if suffix != ".pdf":
        raise HTTPException(400, "只接受 PDF 文件")
    dest = BOOKS_DIR / "imports"
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / f"{prefix}_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}.pdf"
    total = 0
    with open(path, "wb") as out:
        while True:
            chunk = file.file.read(1 << 20)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_PDF_BYTES:
                out.close()
                path.unlink(missing_ok=True)
                raise HTTPException(413, "PDF 超过 220 MB 上限")
            out.write(chunk)
    if total == 0:
        path.unlink(missing_ok=True)
        raise HTTPException(400, "PDF 文件为空")
    return path


def _audio_output_url(path: str | Path) -> str:
    """Audio workers may return a Windows or POSIX path to a generated output."""
    return f"/outputs/{PureWindowsPath(path).name}"


def _output_url(path: str | None) -> str | None:
    """把 data/output 下的本机路径换成浏览器可访问的 /outputs URL。"""
    if not path:
        return None
    try:
        p = Path(path).resolve()
        rel = p.relative_to(OUTPUT_DIR.resolve())
        return f"/outputs/{rel.as_posix()}"
    except Exception:
        return None


def _save_audio(file: UploadFile, prefix: str) -> Path:
    """音频上传保留真实后缀：ASR 按文件头识别，后缀错误会让排障走弯路。"""
    suffix = Path(file.filename or "upload.wav").suffix.lower() or ".wav"
    if suffix not in (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".webm"):
        suffix = ".wav"
    path = (BOOKS_DIR /
            f"{prefix}_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}{suffix}")
    path.write_bytes(_read_upload(file))
    return path


@app.get("/api/debug")
def debug_endpoint():
    """诊断面板：引擎状态、缓存命中、最近请求延迟。

    只读、只含技术字段——**不返回儿童语音、问题原文、页图路径**。
    调试台靠它一眼看出"是模型没加载 / 缓存没命中 / 哪个端点慢"。
    """
    from backend import config as bc
    from backend.agents import (asr_cpu, ocr_text, speech, tts_cpu, tts_warm,
                                voice_pack)
    from backend.scheduler import cache as page_cache

    def _safe(fn, default=None):
        """诊断数据绝不能因为一个模块没装就让整个面板 500。"""
        try:
            return fn()
        except Exception:                       # noqa: BLE001
            return default

    recent = list(_RECENT)
    buckets: dict[str, list[float]] = {}
    for r in recent:
        buckets.setdefault(f"{r['method']} {r['path']}", []).append(float(r["ms"]))
    endpoints = []
    for name, values in sorted(buckets.items()):
        values.sort()
        endpoints.append({
            "endpoint": name,
            "n": len(values),
            "p50": round(values[len(values) // 2], 1),
            "p95": round(values[min(len(values) - 1,
                                    int(len(values) * 0.95))], 1),
            "max": round(values[-1], 1),
        })

    return {
        "service": "pointatlas",
        "instance": {
            "pid": os.getpid(),
            "root": str(bc.ROOT),
            "python": f"{sys.version_info.major}.{sys.version_info.minor}."
                      f"{sys.version_info.micro}",
            "uptime_s": round(time.time() - _STARTED, 1),
        },
        "engines": {
            "tts_cpu": _safe(tts_cpu.info, {}),
            "tts_warm": _safe(tts_warm.stats, {}),
            "voice_pack": _safe(voice_pack.stats, {}),
            "asr_cpu": _safe(asr_cpu.info, {}),
            "speech": _safe(speech.info, {}),
            "ocr": bool(_safe(ocr_text.available, False)),
            "vlm_model": bc.OLLAMA_VLM_MODEL,
            "llm_model": bc.OLLAMA_LLM_MODEL,
            "ollama": bc.OLLAMA_BASE_URL,
        },
        "switches": {
            "character_alive": bc.CHARACTER_ALIVE,
            "character_voice": bc.CHARACTER_VOICE,
            "qa_segment_tts": bc.QA_SEGMENT_TTS,
            "qa_filler": bc.QA_FILLER,
            "guide_v2": bc.GUIDE_V2,
        },
        "cache": _safe(page_cache.stats, {}),
        "tfa": _tfa_summary(),
        "recent": recent[-25:],
        "endpoints": endpoints,
    }


def _tfa_summary() -> dict:
    """端到端首声汇总（按种类分 p50/p95/最近几次）。"""
    rows = list(_TFA)
    if not rows:
        return {"n": 0, "by_kind": {}, "recent": []}
    by_kind: dict[str, list[float]] = {}
    for r in rows:
        by_kind.setdefault(str(r.get("kind") or "-"), []).append(float(r["ms"]))
    summary = {}
    for kind, values in by_kind.items():
        values.sort()
        summary[kind] = {
            "n": len(values),
            "p50": round(values[len(values) // 2], 1),
            "p95": round(values[min(len(values) - 1,
                                    int(len(values) * 0.95))], 1),
            "max": round(values[-1], 1),
        }
    return {"n": len(rows), "by_kind": summary, "recent": rows[-10:]}


@app.get("/api/health")
def health():
    """现场排障入口：实例身份 + CPU 语音引擎 + 视频路由状态。

    投影端探活时要能确认连的是本次启动的实例，而不是上一个残留进程；
    CPU TTS/ASR 权重缺失时也能从这里一眼看出，不必等第一声问候失败。
    """
    import os
    from backend.agents import video_router, speech
    from backend.config import ROOT as CFG_ROOT
    return {
        "ok": True,
        "service": "pointatlas",
        "version": VERSION,
        "video": video_router.describe(),
        "instance": {"pid": os.getpid(), "root": str(CFG_ROOT)},
        # 单 worker 是设计约束：SessionStore / /api/live 都是进程内状态。
        "runtime": {"workers": 1, "state_scope": "process"},
        "cpu_engines": speech.info(),
    }


@app.get("/api/live")
def live_state():
    """网页端跟随投影端：只读当前状态，不触发识别。

    返回 stale=True 表示投影端 8 s 没更新（可能没启动/已退出），
    网页端据此自动退回本地摄像头识别。
    """
    from backend import live
    return live.snapshot()


@app.post("/api/live")
async def live_update(payload: dict = Body(...)):
    """投影端上报：状态名、当前 page_id、页内容。"""
    from backend import live
    live.publish(payload)
    return {"ok": True, "seq": live.snapshot().get("seq", 0)}


@app.post("/api/live/clear")
async def live_clear():
    from backend import live
    live.clear()
    return {"ok": True}


@app.get("/api/features")
def features_state():
    """功能包目录 + 当前开关状态；网页“功能包”页读取。"""
    return features.snapshot()


@app.post("/api/features")
async def features_update(payload: dict = Body(...)):
    """切换一个功能包：{"pack_id": "...", "enabled": true/false}。"""
    pack_id = str(payload.get("pack_id") or "").strip()
    if not pack_id:
        raise HTTPException(400, "缺少 pack_id")
    if "enabled" not in payload:
        raise HTTPException(400, "缺少 enabled")
    if not isinstance(payload["enabled"], bool):
        raise HTTPException(400, "enabled 必须是布尔值")
    try:
        return features.set_enabled(pack_id, payload["enabled"])
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/db/stats")
def db_stats():
    """SQLite/FTS5 旁路索引状态；JSON 主链路不受影响。"""
    try:
        from backend import book_db
        return {"ok": True, **book_db.status(), "rows": book_db.stats()}
    except Exception as exc:                         # noqa: BLE001
        return {"ok": False, "error": str(exc)[:160]}


@app.post("/api/warmup")
async def warmup():
    """显式预热 ASR/TTS（官方 2 秒口径不计冷启动）。

    前端在整书视频就绪后调用一次；投影端启动时已有后台预热，不重复阻塞。
    """
    engines = {}

    def _load(mod: str):
        try:
            m = __import__(f"backend.agents.{mod}", fromlist=["load"])
            m.load()
            return {"ok": True}
        except Exception as exc:                     # noqa: BLE001
            return {"ok": False, "error": str(exc)[:160]}

    for mod in ("asr_cpu", "tts_cpu"):
        engines[mod] = await asyncio.to_thread(_load, mod)

    def _warm_extra():
        """英文 TTS + 本地 LLM 首次加载也属于冷启动，先付掉。"""
        from backend.agents import speech, vlm_story
        out = OUTPUT_DIR / "_warmup_en.wav"
        try:
            speech.speak_to_file("Hello", out, language="en")
        finally:
            out.unlink(missing_ok=True)
        asyncio.run(vlm_story.answer_question("你好", "热身"))

    try:
        await asyncio.wait_for(asyncio.to_thread(_warm_extra), timeout=60)
        engines["en_tts_llm"] = {"ok": True}
    except Exception as exc:                         # noqa: BLE001
        engines["en_tts_llm"] = {"ok": False, "error": str(exc)[:160]}
    try:
        engines["phrases"] = await scheduler.warm_say_phrases()
    except Exception as exc:                         # noqa: BLE001
        engines["phrases"] = {"ok": False, "error": str(exc)[:160]}
    return {"ok": all(v.get("ok") for v in engines.values()),
            "engines": engines}


@app.get("/api/providers")
def providers_status():
    """基础模型服务、预算与并发状态。默认使用本地模型。"""
    from backend.agents import providers
    return providers.status()


@app.get("/api/models")
def models():
    from backend.agents import video_router
    return video_router.describe()


@app.get("/api/resources")
def resources():
    """谁占着 GPU、显存/内存还剩多少、语音走哪个引擎、各视频模型跑不跑得动。"""
    from backend import resource
    from backend.agents import speech
    return {**resource.snapshot(), "budget": resource.budget_report(),
            "speech": speech.info()}


@app.get("/api/safety/rules")
def safety_rules():
    """儿童内容安全规则概览：分类、词表规模、处置动作。"""
    return content_safety.rules_snapshot()


@app.post("/api/safety/check")
async def safety_check(text: str = Form(...), stage: str = Form("output"),
                       age: int = Form(CHILD_AGE)):
    """敏感内容查询：给一段文本，返回分类命中与处置建议（不生成内容）。"""
    if stage not in ("input", "output", "book", "prompt"):
        raise HTTPException(400, "stage 只能是 input/output/book/prompt")
    res = content_safety.check_text(text, stage=stage, age=age)
    data = res.to_dict()
    data["refusal"] = (content_safety.refusal_for(res)
                       if res.action in ("block", "care", "privacy") else "")
    return data


@app.get("/api/book/stats")
def book_stats():
    """本地儿童书目知识库规模与来源统计。"""
    from backend.agents import book_kb
    return book_kb.get_kb().stats()


@app.get("/api/book/search")
def book_search(q: str, limit: int = 8, age: int | None = None,
                language: str | None = None):
    """本地书目检索：书名/作者/主题模糊匹配，命中即可离线回答，不必调云端。"""
    from backend.agents import book_kb
    kb = book_kb.get_kb()
    if not kb.loaded:
        kb.load()
    hits = kb.search(q, limit=min(max(limit, 1), 50), age=age, language=language)
    return {"query": q, "total": len(hits), "items": hits}


@app.get("/api/knowledge/stats")
def knowledge_stats():
    """本地儿童知识库：古诗/童谣/百科/绘本正文规模。"""
    from backend.agents import knowledge_kb
    return knowledge_kb.get_kb().stats()


@app.get("/api/knowledge/search")
def knowledge_search(q: str, kind: str | None = None, limit: int = 5):
    """本地知识检索（kind: poem/rhyme/fact/story）。"""
    from backend.agents import knowledge_kb
    kb = knowledge_kb.get_kb()
    hits = kb.search(q, kind=kind, limit=min(max(limit, 1), 30))
    return {"query": q, "total": len(hits), "items": hits}


@app.post("/api/page")
async def process_page(image: UploadFile = File(...),
                       book_id: str = Form(""),
                       session_id: str = Form("default")):
    path = _save_upload(image, "page")
    if not _image_readable(path):
        path.unlink(missing_ok=True)
        raise HTTPException(400, "无法读取图片，请上传 JPG/PNG/WEBP/BMP")
    try:
        return await scheduler.process_page(
            path, book_id=book_id, session_id=session_id)
    except Exception as exc:
        raise HTTPException(500, f"页处理失败：{exc}") from exc


@app.post("/api/page/{page_id}/video")
async def page_video(page_id: str = PathParam(..., pattern=PAGE_ID_PATTERN),
                     wait: bool = False):
    """为某一页准备"角色动作"视频。

    默认**异步**：先查是否已生成好，好就秒回；没好就把任务排进后台队列并立即返回
    `pending=True`，前端先放轻动效/配音，轮询 `/video/status` 拿到结果再切换。
    单页生成实测 266~418 s，同步等会让每次翻页都转圈五分钟，阅读节奏直接断掉。
    需要旧行为（阻塞到出片）时传 `?wait=1`。
    """
    from backend import media_state
    from backend.agents import video_prefetch

    _require_feature("imagine_studio", "页动画")
    snap = media_state.media_snapshot(page_id)

    def _pending(state: str, reason: str = "", snapshot: dict | None = None):
        s = snapshot or snap
        return {
            "page_id": page_id,
            "pending": state in ("queued", "running", "verifying"),
            "degraded": state != "ready",
            "state": state,
            "video_path": None,
            "video_index": [],
            "audio_path": s["audio_path"],
            "url": s["audio_url"],
            "qa_status": s["qa_status"],
            "retryable": s["retryable"],
            "attempts": s["attempts"],
            "max_attempts": s["max_attempts"],
            "reason": reason or s["reason"] or "正在后台准备动画",
            "reason_code": s["reason_code"],
            "cached": False,
        }

    try:
        if snap["state"] == "ready":
            res = await scheduler.page_video(page_id)      # 命中缓存，秒回
            if isinstance(res, dict):
                res["url"] = snap["video_url"]
                res["state"] = "ready"
            return res
        if snap["state"] == "unsupported":
            return _pending(
                "unsupported", snap["reason"] or "本页更适合静态轻动效")
        if wait:
            # wait=1 与异步 POST 走同一任务入口：先按前台优先级入队，再等
            # 同一个任务完成，不绕过互斥/预算另起一次生成（R06）。
            video_prefetch.submit(
                page_id, video_prefetch.PRIORITY_FOREGROUND, allow_retry=True)
            deadline = time.time() + float(
                os.getenv("VIDEO_WAIT_MAX_S", "600"))
            while time.time() < deadline:
                if (video_prefetch.activity(page_id) is None
                        and video_prefetch.done_state(page_id) is not None):
                    break
                await asyncio.sleep(0.5)
            final = media_state.media_snapshot(page_id)
            if final["state"] == "ready":
                res = await scheduler.page_video(page_id)
                if isinstance(res, dict):
                    res["url"] = final["video_url"]
                    res["state"] = "ready"
                return res
            return _pending(final["state"], final["reason"], snapshot=final)
        # idle/failed -> 生成；verification_required -> 只补检（R07）。
        # allow_retry=True：只有显式 POST 才允许消耗失败页的下一次预算。
        state = video_prefetch.submit(
            page_id, video_prefetch.PRIORITY_FOREGROUND, allow_retry=True)
        if state == "ready":
            res = await scheduler.page_video(page_id)
            if isinstance(res, dict):
                res["state"] = "ready"
            return res
        return _pending(state)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except Exception as exc:
        # 视频两路都失败是设计内的降级（"只保留 TTS 音频 + 静态书页"），
        # 不是服务端错误。返回 200 + degraded，前端立即提示并可播配音，
        # 避免收到 500 后一直轮询等 video_ready。
        audio = OUTPUT_DIR / f"{page_id}.wav"
        has_audio = audio.exists()
        return {
            "page_id": page_id,
            "degraded": True,
            "video_path": None,
            "video_index": [],
            "audio_path": str(audio) if has_audio else None,
            "url": f"/outputs/{page_id}.wav" if has_audio else None,
            "reason": str(exc),
            "cached": False,
        }


# B06：显式重渲染的幂等键（短 TTL，避免重复点击烧 GPU）。
_RERENDER_KEYS: dict[str, tuple[str, float]] = {}


@app.post("/api/page/{page_id}/video/touch")
async def page_video_touch(page_id: str = PathParam(..., pattern=PAGE_ID_PATTERN),
                           frame_time_ms: int = Form(...),
                           x: float = Form(...), y: float = Form(...)):
    """C06：页视频播放中点击（播放器先暂停再发请求）。"""
    return await scheduler.touch_video_frame(
        page_id, int(frame_time_ms), x, y)


@app.post("/api/page/{page_id}/video/rerender")
async def rerender_page_video(
        page_id: str = PathParam(..., pattern=PAGE_ID_PATTERN),
        idempotency_key: str = Form("")):
    """显式重新生成动画：同故事 revision，产生新 render_id。"""
    _require_feature("imagine_studio", "页动画")
    now = time.time()
    for k, (pid, ts) in list(_RERENDER_KEYS.items()):
        if now - ts > 600:
            _RERENDER_KEYS.pop(k, None)
    if idempotency_key:
        hit = _RERENDER_KEYS.get(idempotency_key)
        if hit and hit[0] == page_id:
            return {"page_id": page_id, "pending": True,
                    "state": "queued", "deduplicated": True,
                    "idempotency_key": idempotency_key}
    try:
        res = await scheduler.rerender_page_video(
            page_id, idempotency_key=idempotency_key)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    if idempotency_key:
        _RERENDER_KEYS[idempotency_key] = (page_id, now)
    return res


@app.get("/api/page/{page_id}/video/status")
async def page_video_status(page_id: str = PathParam(..., pattern=PAGE_ID_PATTERN)):
    """查询该页动画的就绪状态（只读，不触发任何 GPU 工作）。"""
    from backend import media_state

    snap = media_state.media_snapshot(page_id)
    out = {
        "page_id": page_id,
        "state": snap["state"],
        "pending": snap["pending"],
        "retryable": snap["retryable"],
        "attempts": snap["attempts"],
        "max_attempts": snap["max_attempts"],
        "qa_status": snap["qa_status"],
        "reason": snap["reason"],
        "reason_code": snap["reason_code"],
        "audio_url": snap["audio_url"],
    }
    if snap["state"] == "ready":
        out["url"] = snap["video_url"]
        from backend.scheduler import cache as _page_cache
        content = _page_cache.get(page_id)
        out["video_index"] = list(getattr(content, "video_index", []) or [])
        out["prompt"] = getattr(content, "video_prompt", "") or ""
    return out


@app.get("/api/status/{page_id}")
def status(page_id: str = PathParam(..., pattern=PAGE_ID_PATTERN)):
    # R04：音频/视频/质检状态统一由 media_state 判定；文件存在不等于 ready。
    from backend import media_state
    snap = media_state.media_snapshot(page_id)
    return {
        "page_id": page_id,
        "audio_ready": snap["audio_ready"],
        "video_ready": snap["video_ready"],
        "audio_path": snap["audio_url"],
        "video_path": snap["video_url"],
        "video_state": snap["state"],
        "qa_status": snap["qa_status"],
        "retryable": snap["retryable"],
        "attempts": snap["attempts"],
        "max_attempts": snap["max_attempts"],
        "reason": snap["reason"],
        "reason_code": snap["reason_code"],
        "ai_notice": AI_NOTICE,
    }


def _find_video_record(video_id: str) -> dict | None:
    """按 video_id 找整书成片记录（published.json 扫描；数量为书×版本级）。"""
    from backend.book_store import read_json
    from backend.config import BOOK_VIDEO_DIR
    for p in BOOK_VIDEO_DIR.glob("*/*/published.json"):
        rec = read_json(p)
        if isinstance(rec, dict) and rec.get("video_id") == video_id:
            return rec
    return None


def _load_video_index(record: dict) -> dict | None:
    from backend.agents import video_targets
    path = record.get("index_path") or ""
    return video_targets.load(path) if path else None


@app.post("/api/books/import")
async def import_book(file: UploadFile = File(...),
                      language: str = Form("auto"),
                      title: str = Form("")):
    """C02：上传整本 PDF → 固定页序、逐页图、全文与坐标。"""
    from backend.agents import book_import
    path = _save_pdf_upload(file)
    try:
        manifest = await asyncio.to_thread(
            book_import.import_pdf, path, language=language, title=title)
    except Exception as exc:
        raise HTTPException(400, f"PDF 导入失败：{exc}") from exc
    finally:
        path.unlink(missing_ok=True)
    return {
        "book_id": manifest["book_id"],
        "title": manifest["title"],
        "source_language": manifest["source_language"],
        "page_count": manifest["page_count"],
        "body_page_count": manifest["body_page_count"],
        "input_sha256": manifest["input_sha256"],
        "pages": [{
            "page_id": p["page_id"],
            "pdf_page_number": p["pdf_page_number"],
            "page_kind": p["page_kind"],
            "source_text_full": p["source_text_full"],
        } for p in manifest["pages"]],
    }


@app.get("/api/books/{book_id}/manifest")
def book_manifest(book_id: str):
    from backend import book_store
    manifest = book_store.load_manifest(book_id)
    if manifest is None:
        raise HTTPException(404, f"没有绘本 {book_id}")
    current = book_store.load_current(book_id)
    return {"manifest": manifest, "current": current}


@app.post("/api/books/{book_id}/generate")
async def generate_book(book_id: str,
                        idempotency_key: str = Form(""),
                        force: bool = Form(False)):
    """C02–C04：异步整书生成（重复幂等键复用同一 job）。"""
    _require_feature("imagine_studio", "整书视频")
    from backend import book_pipeline, book_store
    manifest = book_store.load_manifest(book_id)
    if manifest is None:
        raise HTTPException(404, f"没有绘本 {book_id}")
    if not idempotency_key:
        idempotency_key = f"gen_{book_id}_{book_pipeline.revision_of(manifest)}"
    job = book_pipeline.start(book_id, manifest,
                              idempotency_key=idempotency_key, force=force)
    return job


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    from backend import book_store
    job = book_store.load_job(job_id)
    if job is None:
        raise HTTPException(404, f"没有 job {job_id}")
    return job


@app.get("/api/books/{book_id}/video")
def get_book_video(book_id: str):
    _require_feature("imagine_studio", "整书视频")
    from backend import book_store
    current = book_store.load_current(book_id)
    if current is None:
        return {"book_id": book_id, "state": "not_ready",
                "media_ready": False, "interaction_ready": False,
                "reason": "整书视频尚未完成或未通过检查"}
    return {**current, "state": "ready"}


@app.post("/api/videos/{video_id}/touch")
async def video_touch(video_id: str,
                      frame_time_ms: int = Form(...),
                      x: float = Form(...), y: float = Form(...),
                      with_audio: bool = Form(True),
                      language: str = Form(""),
                      session_id: str = Form("")):
    """C06：播放中点击——返回当前帧对象框/介绍，可朗读。"""
    from backend import book_qa, interaction
    record = _find_video_record(video_id)
    if record is None:
        raise HTTPException(404, f"没有成片 {video_id}")
    index = _load_video_index(record)
    if index is None:
        raise HTTPException(409, "该成片还没有可用交互索引")
    res = interaction.touch(index, int(frame_time_ms), [x, y])
    res.update({"video_id": video_id, "render_id": record.get("render_id", ""),
                "interaction_ready": bool(record.get("interaction_ready"))})
    if res.get("matched") and session_id:
        memory = _interaction_memory(session_id, video_id)
        if res.get("kind") == "entity":
            memory["last_entity_name"] = res.get("name") or ""
            memory["last_entity_id"] = res.get("entity_id") or ""
        else:
            memory["last_text"] = res.get("text") or ""
    if res.get("matched"):
        name = str(res.get("name") or res.get("text") or "")
        desc = str(res.get("description") or "").strip()
        lang = book_qa.detect_language(
            language or name, str(record.get("language") or "zh"))
        res["language"] = lang
        if with_audio:
            try:
                text = (f"This is {name}. {desc}" if lang == "en"
                        else f"这是{name}。{desc}").strip()
                audio = await scheduler.say(text, language=lang)
                res["audio_url"] = _audio_output_url(audio)
                res["audio_path"] = audio
            except Exception as exc:                 # noqa: BLE001
                print(f"[touch] 介绍朗读失败：{exc}")
    return res


@app.post("/api/videos/{video_id}/interact")
async def video_interact(video_id: str,
                         audio: UploadFile | None = File(None),
                         text: str = Form(""),
                         language: str = Form(""),
                         frame_time_ms: int | None = Form(None),
                         interaction_epoch: int = Form(0),
                         stream_audio: bool = Form(False),
                         x: float | None = Form(None),
                         y: float | None = Form(None),
                         session_id: str = Form("web")):
    """C06/C07：播放中语音/文本交互——回答 + 证据 + seek/highlight 动作。

    口径：话音结束 → 用户听到 TTS 首音。先走确定性快路径（播放/定位/
    文字/当前帧），只有开放问答才调 LLM；回答压到 1–2 句，TTS 按问答
    语言选音色，避免跨语言时用错音色。
    """
    from backend import book_qa, interaction
    from backend.agents import content_safety
    t_all = time.time()
    timing: dict[str, float] = {}
    record = _find_video_record(video_id)
    if record is None:
        raise HTTPException(404, f"没有成片 {video_id}")
    index = _load_video_index(record)
    if index is None:
        raise HTTPException(409, "该成片还没有可用交互索引")
    query = (text or "").strip()
    asr_ms = 0
    if audio is not None and audio.filename:
        audio_path = _save_audio(audio, "interact")
        try:
            t0 = time.time()
            asr = await scheduler.transcribe(audio_path)
            query = str(asr.get("text") or "").strip()
            asr_ms = int((time.time() - t0) * 1000)
        finally:
            audio_path.unlink(missing_ok=True)
    if not query:
        raise HTTPException(400, "没有识别到问题")
    timing["asr_ms"] = asr_ms
    answer_lang = book_qa.detect_language(
        query, str(record.get("language") or "zh"))
    qcheck = content_safety.check_text(query, stage="input", age=CHILD_AGE)
    if qcheck.action in ("block", "care", "privacy"):
        answer = content_safety.refusal_for(qcheck)
        audio_out = await scheduler.say(answer, language=answer_lang)
        return {"query": query, "answer": answer,
                "query_language": answer_lang,
                "answer_language": answer_lang,
                "evidence": [], "actions": [], "blocked": True,
                "video_id": video_id, "render_id": record.get("render_id", ""),
                "interaction_epoch": interaction_epoch,
                "session_id": session_id, "timing": timing,
                "latency_ms": int((time.time() - t_all) * 1000),
                "audio_url": _audio_output_url(audio_out)}

    memory = _interaction_memory(session_id, video_id)
    t0 = time.time()
    res = interaction.respond(
        index, query, frame_time_ms=frame_time_ms,
        language=answer_lang, video_record=record,
        interaction_epoch=interaction_epoch, memory=memory,
        point_xy=[x, y] if x is not None and y is not None else None)
    timing["interaction_ms"] = int((time.time() - t0) * 1000)
    answer_lang = res.get("answer_language", answer_lang)
    timing["llm_ms"] = 0
    if res.pop("needs_llm", False):
        intent = str(res.pop("llm_intent", "book_qa"))
        history = dialogue.history_text(
            dialogue.recent_qa(session_id, dialogue.MAX_TURNS), max_turns=3)
        t0 = time.time()
        # 先抽取式快答：答案在正文里就不等 7B 模型（官方 2 秒口径）。
        fast = None
        if intent in ("book_qa", "explain_text"):
            try:
                fast = book_qa.fast_answer(
                    record, index, query, frame_time_ms=frame_time_ms,
                    language=answer_lang, memory=memory)
            except Exception as exc:                 # noqa: BLE001
                print(f"[Interact] 抽取式快答失败：{exc}")
        if fast:
            answer = fast
            res["source"] = "extractive"
            timing["llm_ms"] = 0
        else:
            try:
                if intent == "explain_text":
                    focus = str(res.pop("focus_text", "") or "")
                    answer = await book_qa.answer(
                        record, index, f"请解释这句话的意思：{focus}",
                        frame_time_ms=frame_time_ms, language=answer_lang,
                        history=history)
                elif intent == "locate_scene":
                    # 关键词没命中时不编造跳转；交给 LLM 给一句诚实回答。
                    answer = await book_qa.answer(
                        record, index, query, frame_time_ms=frame_time_ms,
                        language=answer_lang, history=history)
                else:
                    answer = await book_qa.answer(
                        record, index, query, frame_time_ms=frame_time_ms,
                        language=answer_lang, history=history)
                res["source"] = "llm"
            except Exception as exc:                 # noqa: BLE001
                print(f"[Interact] LLM 不可用：{exc}")
                answer = ("I'm not sure about this scene yet."
                          if answer_lang == "en"
                          else "这一页我还没看清楚，等一下再问我好吗？")
                res["source"] = "fallback"
            finally:
                timing["llm_ms"] = int((time.time() - t0) * 1000)
        res["answer"] = answer
    else:
        res["source"] = "interaction"
    res["answer"] = book_qa.clip_answer(
        res.get("answer") or "", answer_lang, INTERACT_MAX_ANSWER_CHARS)
    t0 = time.time()
    if stream_audio:
        # 分句流式：响应立刻返回，前端随后拉 /api/tts/stream 逐句播放，
        # 首句合成完就能出声，不必等整段回答。
        res["tts_stream"] = {"text": res.get("answer") or "",
                             "language": answer_lang, "url": "/api/tts/stream"}
    else:
        try:
            audio_out = await scheduler.say(res.get("answer") or "",
                                            language=answer_lang)
            res["audio_url"] = _audio_output_url(audio_out)
            res["audio_path"] = audio_out
        except Exception as exc:                     # noqa: BLE001
            print(f"[Interact] 回答朗读失败：{exc}")
    timing["tts_ms"] = int((time.time() - t0) * 1000)
    timing["total_ms"] = int((time.time() - t_all) * 1000)
    res.update({"query": query, "query_language": answer_lang,
                "answer_language": answer_lang,
                "video_id": video_id,
                "render_id": record.get("render_id", ""),
                "session_id": session_id,
                "latency_ms": timing["total_ms"],
                "timing": timing})
    try:
        turn = dialogue.append(
            session_id, kind="qa", page_id="", query=query,
            answer=res.get("answer", ""),
            video_path=str(record.get("video_path") or ""),
            blocked=False, history_eligible=True,
            source=res.get("source") or "interaction")
        res["turn_id"] = turn["turn_id"]
    except Exception as exc:                         # noqa: BLE001
        print(f"[Interact] 历史写入失败：{exc}")
    return res


@app.post("/api/regen/{page_id}")
async def regen(page_id: str = PathParam(..., pattern=PAGE_ID_PATTERN)):
    _require_feature("imagine_studio", "页动画")
    try:
        return await scheduler.regen(page_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, f"重跑失败：{exc}") from exc


@app.post("/api/regen")
async def regen_form(page_id: str = Form(..., pattern=PAGE_ID_PATTERN)):
    return await regen(page_id)


@app.post("/api/touch")
async def touch(page_id: str = Form(..., pattern=PAGE_ID_PATTERN), x: float = Form(...),
                y: float = Form(...), name: str | None = Form(None),
                voice: str = Form("")):
    return await scheduler.touch_recognize(page_id, x, y, name=name,
                                          voice=voice or None)


@app.post("/api/asr")
async def asr_endpoint(audio: UploadFile = File(...),
                       language: str = Form("")):
    path = _save_audio(audio, "asr")
    try:
        if language:
            return await scheduler.transcribe(path, language=language)
        return await scheduler.transcribe(path)
    except Exception as exc:
        raise HTTPException(500, f"语音识别失败：{exc}") from exc
    finally:
        # 识别完就删临时音频：常开模式一天能产生上千个文件
        path.unlink(missing_ok=True)


@app.post("/api/qa")
async def qa(audio: UploadFile | None = File(None),
             page_id: str = Form(..., pattern=PAGE_ID_PATTERN),
             session_id: str = Form("default"),
             text: str = Form(""),
             asr_token: str = Form(""),
             language: str = Form(""),
             character: str = Form(""),
             voice: str = Form(""),
             frame_time_ms: int | None = Form(None)):
    # character/voice：投影端指到角色后带来的"角色名 + 音色"，空则行为不变。
    # C08/O01：投影端已用同一次录音做过 ASR，可凭令牌复用文本，不再重复识别。
    if asr_token and text.strip():
        try:
            kwargs = {"session_id": session_id, "asr_token": asr_token}
            if language:
                kwargs["language"] = language
            if frame_time_ms is not None:
                kwargs["frame_time_ms"] = frame_time_ms
            if character:
                kwargs["character"] = character
            if voice:
                kwargs["voice"] = voice
            res = await scheduler.voice_qa_text(text, page_id, **kwargs)
        except PermissionError as exc:
            raise HTTPException(400, str(exc)) from exc
        except ValueError as exc:
            # 文本过长等输入问题：400 而不是 500，前端能直接提示孩子重说。
            raise HTTPException(400, str(exc)) from exc
        if res.get("audio_path"):
            res["url"] = _audio_output_url(res['audio_path'])
        return res
    if audio is None or not audio.filename:
        raise HTTPException(400, "缺少音频或有效的 ASR 令牌")
    path = _save_audio(audio, "qa")
    try:
        kwargs = {"session_id": session_id}
        if language:
            kwargs["language"] = language
        if frame_time_ms is not None:
            kwargs["frame_time_ms"] = frame_time_ms
        if character:
            kwargs["character"] = character
        if voice:
            kwargs["voice"] = voice
        res = await scheduler.voice_qa(path, page_id, **kwargs)
    finally:
        path.unlink(missing_ok=True)
    # audio_path 是本机绝对路径（投影端同机播放用）；浏览器请用 url
    if res.get("audio_path"):
        res["url"] = _audio_output_url(res['audio_path'])
    return res


@app.post("/api/page/{page_id}/ask")
async def page_ask(page_id: str,
                   text: str = Form(""),
                   session_id: str = Form("default"),
                   frame_time_ms: int | None = Form(None)):
    """单页文字直问：澄清候选按钮/键盘输入用，不需要录音和 ASR 令牌。"""
    if not re.fullmatch(PAGE_ID_PATTERN, page_id or ""):
        raise HTTPException(400, "page_id 不合法")
    try:
        res = await scheduler.voice_qa_direct(
            text, page_id, session_id=session_id,
            frame_time_ms=frame_time_ms)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if res.get("audio_path"):
        res["url"] = _audio_output_url(res['audio_path'])
    return res


@app.get("/api/session/{session_id}/history")
def session_history(session_id: str, limit: int = 20):
    """多模态对话历史：每轮含孩子录音、页图、回答音频和视频路径。"""
    turns = dialogue.recent(session_id, min(max(int(limit), 1), 50))
    for turn in turns:
        for key in ("user_audio", "answer_audio", "page_image", "video_path"):
            url = _output_url(turn.get(key))
            if url:
                turn[f"{key}_url"] = url
    return {"session_id": session_id, "turns": turns}


@app.post("/api/telemetry")
def telemetry_event(session_id: str = Form("web"),
                    event: str = Form(...),
                    turn_id: str = Form(""),
                    trace_id: str = Form(""),
                    latency_ms: float = Form(0.0),
                    language: str = Form("")):
    """C08：客户端首音/播放事件（只收技术字段，不收音频/原文）。"""
    from backend import telemetry
    telemetry.record(session_id, event, turn_id=turn_id, trace_id=trace_id,
                     latency_ms=round(float(latency_ms), 1),
                     language=language)
    # 首声事件单独留一份在内存：诊断面板要按"种类"看 p50/p95，
    # telemetry 落盘是按 session 组织的，跨 session 聚合不方便。
    if event == "first_audio":
        _TFA.append({"t": round(time.time(), 1), "kind": turn_id or "-",
                     "ms": round(float(latency_ms), 1)})
    return {"ok": True}


@app.get("/api/sessions/{session_id}/latency")
def session_latency(session_id: str):
    from backend import telemetry
    return telemetry.stats(session_id)


@app.get("/api/sessions/{session_id}/turns")
def session_turns(session_id: str, limit: int = 50, offset: int = 0):
    """C09：当前会话完整交互记录（分页，最新在前），不只最后 30 轮。"""
    return dialogue.all_turns(session_id, limit=limit, offset=offset)


@app.get("/api/report")
def reading_report_endpoint(session_id: str = "default",
                            hours: float | None = None, write: int = 0):
    """家长端阅读报告：聚合本地阅读轨迹/问答/生词（零 GPU、零网络）。

    默认只返回报告数据；write=1 时另存本地文件
    data/reports/reading_report_<ts>.{json,md}，返回其路径。
    """
    from backend.agents import reading_report
    _require_feature("family_report", "亲子报告")
    since = (time.time() - hours * 3600.0) if hours else None
    report = reading_report.build_report(session_id=session_id, since=since)
    result = {"report": report}
    if write:
        result.update(reading_report.write_report(report))
    return result


@app.post("/api/annotation")
async def add_annotation(page_id: str = Form(..., pattern=PAGE_ID_PATTERN),
                         audio: UploadFile = File(...),
                         text: str = Form(""),
                         title: str = Form("")):
    """家长录一句话绑到某一页。孩子翻到这一页会先听到它，再听故事。

    只存本机（data/annotations/<page_id>/），不上云、不进日志、不发任何请求。
    说话的是监护人，不做内容审查；但仍限制时长与条数，防止误传把存储打爆。
    """
    from backend.agents import annotations

    path = _save_audio(audio, "annot")
    try:
        meta = annotations.add(page_id, path, text=text, title=title)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:                    # noqa: BLE001
        raise HTTPException(500, f"保存批注失败：{exc}") from exc
    finally:
        path.unlink(missing_ok=True)
    return {
        "ok": True,
        "page_id": page_id,
        "annotation": {k: meta.get(k) for k in
                       ("id", "page_id", "created_at", "duration_s",
                        "text", "title")},
        "url": f"/api/annotation_audio/{page_id}/{meta['id']}",
    }


@app.get("/api/annotations/{page_id}")
def list_annotations(page_id: str = PathParam(..., pattern=PAGE_ID_PATTERN)):
    """这一页有哪些家长批注（调试台列表用，不回传音频内容）。"""
    from backend.agents import annotations

    items = annotations.list_for(page_id)
    return {
        "page_id": page_id,
        "count": len(items),
        "max_per_page": annotations.MAX_PER_PAGE,
        "max_seconds": annotations.MAX_SECONDS,
        "items": [{k: it.get(k) for k in
                   ("id", "created_at", "duration_s", "text", "title")}
                  | {"url": f"/api/annotation_audio/{page_id}/{it.get('id')}"}
                  for it in items],
    }


@app.get("/api/annotation_audio/{page_id}/{ann_id}")
def annotation_audio(page_id: str = PathParam(..., pattern=PAGE_ID_PATTERN),
                     ann_id: str = PathParam(..., pattern=r"^[0-9a-f]{6,32}$")):
    """播放某条批注（调试台试听）。只读本机文件，路径已收窄。"""
    from backend.agents import annotations

    for it in annotations.list_for(page_id):
        if str(it.get("id")) == ann_id and Path(str(it.get("wav"))).is_file():
            return FileResponse(str(it["wav"]), media_type="audio/wav",
                                filename=f"{ann_id}.wav")
    raise HTTPException(404, "没有这条批注")


@app.delete("/api/annotation/{page_id}/{ann_id}")
def delete_annotation(page_id: str = PathParam(..., pattern=PAGE_ID_PATTERN),
                      ann_id: str = PathParam(..., pattern=r"^[0-9a-f]{6,32}$")):
    """删一条批注。"""
    from backend.agents import annotations

    return {"ok": annotations.remove(page_id, ann_id), "page_id": page_id}


@app.get("/api/vocab")
def vocab_list(stage_max: int | None = None, limit: int = 200):
    """生字本：按 stage 升序（越靠前越不熟）。只读本机账本。"""
    _require_feature("lit_learning", "识字复习")
    from backend.agents import vocab_ledger

    return {
        "stats": vocab_ledger.stats(),
        "items": vocab_ledger.list_words(stage_max=stage_max, limit=limit),
    }


@app.get("/api/vocab/due")
def vocab_due(limit: int = 20):
    """今天该复习的字（间隔复习到期）。卡片界面的数据源。"""
    _require_feature("lit_learning", "识字复习")
    from backend.agents import vocab_ledger

    return {"items": vocab_ledger.due(limit=limit),
            "stats": vocab_ledger.stats()}


@app.post("/api/vocab/review")
def vocab_review(ch: str = Form(...), passed: bool = Form(...)):
    """复习反馈：认识了 / 还不熟。推进或回退 stage 与下次到期时间。"""
    _require_feature("lit_learning", "识字复习")
    from backend.agents import vocab_ledger

    ch = str(ch or "").strip()[:1]
    if not ch:
        raise HTTPException(400, "缺少汉字")
    vocab_ledger.grade(ch, passed=passed)
    return {"ok": True, "ch": ch, "stats": vocab_ledger.stats()}


@app.get("/api/plan")
def plan_current():
    """本周阅读计划 + 分龄参数（家长视图的数据源）。"""
    from backend.agents import reading_plan
    from backend.config import CHILD_AGE

    return reading_plan.current(CHILD_AGE)


@app.post("/api/plan/week")
def plan_set_week(book_id: str = Form(""), book_title: str = Form(""),
                  pages: str = Form(""), goal: str = Form(""),
                  done_pages: int = Form(0)):
    """家长改本周精读计划。"""
    from backend.agents import reading_plan
    from backend.config import CHILD_AGE

    return reading_plan.set_week(CHILD_AGE, {
        "book_id": book_id, "book_title": book_title,
        "pages": pages, "goal": goal, "done_pages": done_pages,
    })


@app.post("/api/co_read")
async def co_read_endpoint(page_id: str = Form(..., pattern=PAGE_ID_PATTERN),
                           session_id: str = Form("default"),
                           text: str = Form(""),
                           turn: int = Form(0),
                           voice: str = Form("")):
    """对话式阅读：CROWD 提问 / PEER 应答（纯规则，零 LLM、零网络）。

    - 不带 text → 按 turn 轮转给下一句 CROWD 提问（讲述结束后问孩子）
    - 带 text   → 孩子在回答上一问：评估 → 扩展 → 请他说完整

    依据：对话式阅读（PEER/CROWD）是少数经随机对照试验验证的共读方法，
    已被 WHO 纳入养育终身健康倡议。原来的实现只有一句固定 open_question，
    答完只说"说得真好"，既没评估也没扩展。
    """
    from backend.agents import co_read
    from backend.scheduler import cache as page_cache

    content = page_cache.get(page_id)
    if content is None:
        raise HTTPException(404, "这一页还没识别，先翻到这一页再看")
    scheduler._ensure_crowd(content)
    idx = max(0, int(turn))
    from backend.config import CHILD_AGE
    if str(text or "").strip():
        res = co_read.reply(content, text, index=idx)
    else:
        res = co_read.prompt(content, turn=idx, age=CHILD_AGE)
    line = str(res.get("text") or "")
    audio_out, t_tts = None, 0.0
    if line:
        if voice:
            audio_out, t_tts = await scheduler._speak_answer(line, voice=voice)
        else:
            audio_out, t_tts = await scheduler._speak_answer(line)
    return {
        "page_id": page_id,
        "session_id": session_id,
        "mode": res.get("mode") or "prompt",
        "kind": res.get("kind") or "",
        "label": res.get("label") or "",
        "text": line,
        "audio_path": audio_out,
        "url": (_audio_output_url(audio_out) if audio_out else None),
        # 诊断字段：哪一点说对了（point）、补了什么（extra）、被降档了没有（mode）
        "point": res.get("point") or "",
        "extra": res.get("extra") or "",
        "timing": {"llm": 0.0, "tts": t_tts},
    }


@app.post("/api/read_aloud")
async def read_aloud_endpoint(page_id: str = Form(..., pattern=PAGE_ID_PATTERN),
                              target: str = Form(""),
                              audio: UploadFile | None = File(None),
                              heard: str = Form(""),
                              session_id: str = Form("default"),
                              language: str = Form(""),
                              voice: str = Form("")):
    """跟读检测：录音 → 字级对齐 → 一句鼓励。

    只报"漏读"不报"读错"：ASR 的同音误识会冤枉孩子。
    `heard` 仅供调试/离线校验（不传 audio 时才用）。
    """
    if not str(target or "").strip():
        raise HTTPException(400, "缺少要读的句子")
    path = None
    try:
        if audio is not None:
            path = _save_audio(audio, "read")
        return await scheduler.read_aloud_check(
            page_id, target, audio_path=path, heard=heard,
            language=language, voice=voice)
    except Exception as exc:                    # noqa: BLE001
        raise HTTPException(500, f"跟读检测失败：{exc}") from exc
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


@app.post("/api/chat")
async def chat_endpoint(text: str = Form(...), session_id: str = Form("default")):
    """陪伴闲聊（GPU 空闲时复用常驻 7B）：情绪陪伴，无游戏机制。"""
    res = await scheduler.companion_chat(text, session_id=session_id)
    if res.get("audio_path"):
        res["url"] = _audio_output_url(res['audio_path'])
    return res


@app.post("/api/dict")
async def dict_endpoint(char: str = Form(...)):
    """汉字解释（点字朗读用）：本地字典优先，缺失时 LLM 生成并落盘。"""
    return await scheduler.explain_char(char)


@app.post("/api/recall")
async def recall_endpoint(page_id: str = Form(""), session_id: str = Form("default")):
    """读后回顾：从本地阅读轨迹里讲刚才读过的几页（无 GPU / 无 LLM / 无评分）。"""
    res = await scheduler.recall(page_id, session_id=session_id)
    if res.get("audio_path"):
        res["url"] = _audio_output_url(res['audio_path'])
    return res


@app.post("/api/tts")
async def tts_endpoint(text: str = Form(...)):
    try:
        path = await scheduler.say(text)
        # 同机播放用绝对路径；浏览器请用 /outputs/{name}
        return {"audio_path": path, "url": _audio_output_url(path)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, f"TTS 失败：{exc}") from exc


@app.post("/api/tts/stream")
async def tts_stream_endpoint(text: str = Form(...), language: str = Form("")):
    """分句流式合成：NDJSON，每行一句 {index,text,url}，最后一行 {done}。

    前端边收边播：第一句合成完即可出声，整段长回答不再等全部合成。
    """
    from backend.agents import speech
    sentences = speech.split_sentences(text)
    if not sentences:
        raise HTTPException(400, "没有可合成文本")

    async def gen():
        t0 = time.time()
        for i, sentence in enumerate(sentences):
            try:
                path = await scheduler.say(sentence, language=language)
                yield json.dumps({"index": i, "text": sentence,
                                  "url": _audio_output_url(path),
                                  "tts_ms": int((time.time() - t0) * 1000)},
                                 ensure_ascii=False) + "\n"
            except Exception as exc:                 # noqa: BLE001
                yield json.dumps({"index": i, "text": sentence,
                                  "error": str(exc)[:160]},
                                 ensure_ascii=False) + "\n"
        yield json.dumps({"done": True, "segments": len(sentences),
                          "tts_ms": int((time.time() - t0) * 1000)},
                         ensure_ascii=False) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


@app.post("/api/voice/speed")
def voice_speed_endpoint(speed: float = Form(...)):
    """设置全局 TTS 语速总闸（孩子“慢一点/快一点”）。有界，返回生效值。"""
    from backend.agents import speech
    return {"speed": speech.set_speed(speed)}


@app.post("/api/scene")
async def scene(image: UploadFile = File(...), prompt: str = Form("")):
    from backend.agents import video_router
    check = content_safety.check_text(prompt or "儿童绘本插画", stage="prompt")
    if not check.safe:
        raise HTTPException(400, f"场景提示词未通过儿童安全审查：{check.reason}")
    path = _save_upload(image, "scene")
    # 首帧图内嵌文字审查：本地 OCR 提取图中文字过 check_text（部分缓解；
    # 图像语义本身无审核模型，仍是已知缺口）。OCR 不可用时放行并记日志。
    try:
        icheck = content_safety.check_image_text(path, stage="input")
        if not icheck.safe:
            raise HTTPException(
                400, f"首帧图内嵌文字未通过儿童安全审查：{icheck.reason}")
    except HTTPException:
        raise
    except Exception as exc:
        print(f"[safety] 首帧图审查异常（不阻断生成）：{exc}")
    try:
        import asyncio
        from backend import media_state
        # F06：探索场景也必须走 staging → 发布记录，否则 /outputs 静态门禁
        # 会拒绝未发布的 mp4（生成成功但浏览器拿到 404）。
        stem = f"scene_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
        staged = media_state.staging_dir() / f"{stem}.mp4"
        out = await asyncio.to_thread(
            video_router.generate_scene_video, path,
            prompt or "儿童绘本插画", staged)
        final = OUTPUT_DIR / f"{stem}.mp4"
        media_state.publish(staged, final, stem, qa_sig=None,
                            audio_source="none")
        return {"video_path": str(final), "url": f"/outputs/{final.name}",
                "ai_notice": AI_NOTICE}
    except Exception as exc:
        # 探索态视频两路都失败同样按设计降级：回静态分支，不让前端收到 500 卡住
        return {"video_path": None, "url": None, "degraded": True,
                "reason": str(exc), "ai_notice": AI_NOTICE}


@app.post("/api/max/trial")
def max_trial_endpoint(enabled: bool = Form(...)):
    """开机 Max 试用模式开关（后端进程级，默认关）。

    打开后：页理解优先走云端 dpsk；场景视频走 wan2.6-i2v-flash，
    并严格限制本次进程只生成 1 条 ≤5 秒的视频。
    """
    from backend import max_trial
    return max_trial.set_enabled(enabled)


@app.post("/api/pinyin")
async def pinyin(text: str = Form(""), layout: str = Form("bar"),
                 per_line: int | None = Form(None), additive: bool = Form(True),
                 image: UploadFile | None = File(None)):
    """一段字 → 注音成图 + 每字包围盒。

    layout=bar/page 用 text 重排；layout=ocr 必须给 image，用 OCR 字框把拼音贴到
    原印刷字正上方（小学注音教材那样）。additive=True 按加色叠加（投影口径）。
    """
    from PIL import Image
    from backend.agents import pinyin_label

    base = None
    if image is not None and image.filename:
        base = Image.open(_save_upload(image, "pinyin"))
    try:
        if layout == "ocr":
            if base is None:
                raise HTTPException(400, "layout=ocr 需要同时上传 image")
            ann = pinyin_label.annotate_inplace(base)
            # OCR 识别出的书页原文会连同拼音直接投给孩子看，与 else 分支的
            # text 一样必须先过儿童安全审查，否则印刷原文可绕过故事层审查。
            # 这里用 HTTPException 明确抛 400（不是 ValueError），既与 else
            # 口径一致，也不会被下面的 `except ValueError` 捕获重包装。
            check = content_safety.check_text(
                ann.to_dict().get("text", ""), stage="output")
            if not check.safe:
                raise HTTPException(
                    400, f"注音文本未通过儿童安全审查：{check.reason}")
        else:
            if not text.strip():
                raise HTTPException(400, "缺少 text")
            # 注音成图会直接投给孩子看：与 /api/scene 一样先过儿童安全审查，
            # 否则任意 text 绕过故事层的安全审查直接显示。
            check = content_safety.check_text(text, stage="output")
            if not check.safe:
                raise HTTPException(400, f"注音文本未通过儿童安全审查：{check.reason}")
            ann = pinyin_label.annotate(text, layout=layout, per_line=per_line)
    except NotImplementedError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if base is None:
        base = Image.new("RGB", ann.size, (0, 0, 0))
    # 毫秒在并发/快速连发时仍会撞名，补 6 位随机后缀保证唯一（§12.2 毫秒撞名）。
    out = OUTPUT_DIR / f"pinyin_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}.png"
    pinyin_label.save(pinyin_label.compose(base, ann, additive=additive), out)
    return {**ann.to_dict(), "png": str(out), "url": f"/outputs/{out.name}"}

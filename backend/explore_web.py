"""Standalone public surface. Never mount the local console or its media directories."""
import asyncio
from contextlib import asynccontextmanager, nullcontext, suppress
from io import BytesIO
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.responses import FileResponse, HTMLResponse, JSONResponse

from backend.explore_asr import MAX_ASR_BYTES, remote_asr_enabled
from backend.explore_routes import MAX_FILE_BYTES, Sessions, remote_speech_enabled, router
from backend.explore_speech import speech_provider

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
ASSETS = frozenset({
    "explore.css", "explore.js",
    "sample-ticket.png", "sample-cat.png", "sample-coffee.png", "sample-astronaut.png",
    "kanshan-front.png", "kanshan-side.png", "kanshan-profile.png",
    "kanshan-line-front.png", "kanshan-line-side.png", "kanshan-line-profile.png",
    "ZCOOLKuaiLe-Regular.ttf",
    "mascot3d.js", "three.module.min.js", "three-LICENSE.txt",
    "marquee.js", "marquee-worker.js",   # 暖金流光主体抠图与宝藏轮廓
    "object-highlight.mjs", "object-highlight.css",  # Apple 风格物体浮起选中动效组件
})


class RequestLimits:
    """Bound even chunked uploads before the multipart parser can spool files."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        if scope["path"] == "/api/explore/image":
            limit = MAX_FILE_BYTES + 32 * 1024
        elif scope["path"] == "/api/explore/asr":
            limit = MAX_ASR_BYTES + 32 * 1024
        elif scope["path"] == "/api/explore/memory":
            limit = 16 * 1024
        else:
            limit = 8 * 1024
        headers = dict(scope["headers"])
        try:
            declared = int(headers.get(b"content-length", b"0"))
        except ValueError:
            return await JSONResponse({"detail": "请求无效。"}, 400)(scope, receive, send)
        too_large = JSONResponse({"detail": "请求太大，请缩小图片或文字。"}, 413)
        if declared > limit:
            return await too_large(scope, receive, send)
        # Keep single ASGI chunks as-is. With fragmented uploads release the
        # aggregate buffer as soon as the downstream parser receives its bytes.
        buffer = BytesIO()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            payload = message.get("body", b"")
            if buffer.tell() + len(payload) > limit:
                return await too_large(scope, receive, send)
            if not message.get("more_body"):
                break
            buffer.write(payload)
        if buffer.tell():
            buffer.write(payload)
            payload = buffer.getvalue()
        buffer.close()
        del message

        async def buffered_receive():
            nonlocal payload
            if payload is None:
                return await receive()
            message = {"type": "http.request", "body": payload, "more_body": False}
            payload = None
            return message

        await self.app(scope, buffered_receive, send)


def create_app(*, model_lifespan=nullcontext):
    @asynccontextmanager
    async def lifespan(app):
        async def expire_idle():
            while True:
                await asyncio.sleep(60)
                app.state.sessions.expire()

        # Uvicorn may replay SIGTERM after ASGI shutdown. Release the model
        # here while the application's shutdown handlers are still running.
        with model_lifespan():
            cleanup = asyncio.create_task(expire_idle())
            try:
                yield
            finally:
                cleanup.cancel()
                app.state.sessions.close()
                await asyncio.gather(*app.state.sessions.workers, return_exceptions=True)
                with suppress(asyncio.CancelledError):
                    await cleanup

    app = FastAPI(title="指间万象", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.sessions = Sessions()
    app.state.decoders = asyncio.Semaphore(2)
    app.state.remote_speech = asyncio.Semaphore(4)
    app.state.remote_asr = asyncio.Semaphore(4)
    app.add_middleware(RequestLimits)
    app.include_router(router)
    # 抠图描边跑马灯 demo 的运行时与模型（前端 assets/vendor/marquee、assets/models）。
    # 目录存在才挂出来：没放模型时页面照常工作，只是 ?marquee=1 加载失败后自动退回圈选。
    for name in ("vendor/marquee", "models"):
        directory = FRONTEND / "assets" / name
        if directory.is_dir():
            app.mount("/assets/" + name, StaticFiles(directory=str(directory)),
                      name="marquee-" + name.replace("/", "-"))

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, exc):
        # Keep the validation detail structure without echoing input or contexts
        # that can contain user text, non-finite numbers, or unpaired surrogates.
        return JSONResponse({"detail": [
            {"type": error["type"], "msg": error["msg"],
             "loc": error["loc"][:-1] if error["type"] == "extra_forbidden" else error["loc"]}
            for error in exc.errors()
        ]}, status_code=422)

    @app.middleware("http")
    async def private_responses(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/")
    async def explore_page():
        from backend.agents.point_vision import point_name_provider
        from backend.agents.zhida_narrator import qwen_followup_available
        vision_provider = point_name_provider()
        cloud_vision = vision_provider in {"deepseek", "qwen"}
        custom_voice = remote_speech_enabled()
        custom_asr = remote_asr_enabled()
        cloud_followup = qwen_followup_available()
        if not (cloud_vision or custom_voice or custom_asr or cloud_followup):
            return FileResponse(FRONTEND / "explore.html", media_type="text/html")
        page = (FRONTEND / "explore.html").read_text(encoding="utf-8")
        if vision_provider == "deepseek":
            notice = "<p>本页使用 DeepSeek 识图。点选需要模型识别的细节时，会向它发送整图缩略图和所点位置的局部图。</p>"
            page = page.replace("<!-- vision-provider-notice -->", notice)
        elif vision_provider == "qwen":
            notice = "<p>本页使用阿里云百炼 Qwen 识图。点选需要模型识别的细节时，会向它发送整图缩略图和所点位置的局部图。</p>"
            page = page.replace("<!-- vision-provider-notice -->", notice)
        notices = []
        if custom_voice:
            page = page.replace('id="read-aloud"', 'id="read-aloud" data-remote-tts="true"', 1)
            if speech_provider() == "bailian":
                notices.append("<p>开启朗读时，讲解文字将发送给阿里云百炼生成语音。</p>")
        if custom_asr:
            page = page.replace('id="mic"', 'id="mic" data-remote-asr="true"', 1)
            notices.append("<p>使用语音提问时，录音将发送给阿里云百炼识别。请避开姓名、住址和联系方式。</p>")
        if cloud_followup:
            notices.append("<p>生成追问回复和互动引导时，经过筛查的提问和近期对话文字可能发送给阿里云百炼。</p>")
        if notices:
            page = page.replace("<!-- speech-provider-notice -->", "\n".join(notices))
        return HTMLResponse(page)

    @app.get("/assets/{name}")
    async def public_asset(name: str):
        if name not in ASSETS or not (FRONTEND / "assets" / name).is_file():
            raise HTTPException(404)
        return FileResponse(FRONTEND / "assets" / name)

    return app


app = create_app()

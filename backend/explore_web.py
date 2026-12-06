"""Standalone public surface. Never mount the local console or its media directories."""
import asyncio
from contextlib import asynccontextmanager, nullcontext, suppress
from io import BytesIO
from pathlib import Path

from fastapi import FastAPI, HTTPException
from starlette.responses import FileResponse, HTMLResponse, JSONResponse

from backend.explore_routes import MAX_FILE_BYTES, Sessions, remote_speech_enabled, router
from backend.explore_speech import speech_provider

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
ASSETS = frozenset({"explore.css", "explore.js", "sample-ticket.png",
                    "sample-cat.png", "sample-coffee.png", "sample-astronaut.png",
                    "kanshan-front.png", "kanshan-side.png", "kanshan-profile.png"})


class RequestLimits:
    """Bound even chunked uploads before the multipart parser can spool files."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        is_upload = scope["path"] == "/api/explore/image"
        limit = MAX_FILE_BYTES + 32 * 1024 if is_upload else 8 * 1024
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
    app.state.remote_speech = asyncio.Semaphore(1)
    app.add_middleware(RequestLimits)
    app.include_router(router)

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
        cloud_vision = point_name_provider() == "deepseek"
        custom_voice = remote_speech_enabled()
        if not (cloud_vision or custom_voice):
            return FileResponse(FRONTEND / "explore.html", media_type="text/html")
        page = (FRONTEND / "explore.html").read_text(encoding="utf-8")
        if cloud_vision:
            notice = "<p>本页使用 DeepSeek 识图。点选需要模型识别的细节时，会向它发送整图缩略图和所点位置的局部图。</p>"
            page = page.replace("<!-- vision-provider-notice -->", notice)
        if custom_voice:
            page = page.replace('id="read-aloud"', 'id="read-aloud" data-remote-tts="true"', 1)
            if speech_provider() == "bailian":
                notice = "<p>开启朗读时，讲解文字将发送给阿里云百炼生成语音。</p>"
                page = page.replace("<!-- speech-provider-notice -->", notice)
        return HTMLResponse(page)

    @app.get("/assets/{name}")
    async def public_asset(name: str):
        if name not in ASSETS or not (FRONTEND / "assets" / name).is_file():
            raise HTTPException(404)
        return FileResponse(FRONTEND / "assets" / name)

    return app


app = create_app()

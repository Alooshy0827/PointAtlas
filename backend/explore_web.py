"""Standalone public surface. Never mount the local console or its media directories."""
import asyncio
import json
import logging
import re
import time
from contextlib import asynccontextmanager, nullcontext, suppress
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from backend.explore_asr import MAX_ASR_BYTES, remote_asr_enabled
from backend.explore_health import ModerationHealth, SearchHealth, vision_health
from backend.explore_http import PublicCompression, RequestBudget, response_policy
from backend.explore_limits import capacity
from backend.agents.point_vision import local_model
from backend.explore_routes import MAX_FILE_BYTES, Sessions, remote_speech_enabled, router
from backend.explore_speech import speech_provider
from backend.explore_voice import SpeechSlots, voice_concurrency
from backend.zhihu_oauth import (
    PENDING_COOKIE,
    PENDING_TTL_SECONDS,
    SESSION_COOKIE,
    ZhihuOAuthStore,
    build_authorize_url,
    exchange_code_for_token,
    fetch_user_profile,
    fetch_user_recent_favorites,
    load_oauth_config,
)

LOG = logging.getLogger("uvicorn.error.pointatlas.http")
FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
ASSETS = frozenset({
    "explore.css", "explore.js", "explore-health.mjs", "solo-gate.mjs",
    "sample-ticket.png", "sample-cat.png", "sample-coffee.png", "sample-astronaut.png", "sample-eaves.jpg",
    "eaves-name.png", "eaves-use.png",
    "kanshan-front.png", "kanshan-side.png", "kanshan-profile.png",
    "kanshan-line-front.png", "kanshan-line-side.png", "kanshan-line-profile.png",
    "ZCOOLKuaiLe-Regular.ttf", "ZCOOLKuaiLe-OFL.txt",
    "kuai-le.css", "ZCOOLKuaiLe-ui.woff2", "ZCOOLKuaiLe-extra.woff2",
    "mascot3d.js", "three.module.min.js", "three-LICENSE.txt",
    "marquee.js", "marquee-worker.js",   # 暖金流光主体抠图与宝藏轮廓
    "page-session.mjs",
    "object-highlight.mjs", "object-highlight.css",  # Apple 风格物体浮起选中动效组件
})


def marquee_installed():
    required = ("models/u2netp/u2netp.onnx", "vendor/marquee/ort.bundle.min.mjs",
                "vendor/marquee/ort/ort-wasm-simd-threaded.jsep.mjs",
                "vendor/marquee/ort/ort-wasm-simd-threaded.jsep.wasm")
    return all((FRONTEND / "assets" / name).is_file() for name in required)


class RequestLimits:
    """Bound even chunked uploads before the multipart parser can spool files."""
    def __init__(self, app):
        self.app = app
        # Keep the memory cost of large request bodies independent of the
        # socket budget reserved for simultaneous browser page loads.
        self.uploads = asyncio.Semaphore(capacity("POINTATLAS_UPLOAD_SLOTS", 24, 48))
        self.upload_wait = capacity("POINTATLAS_UPLOAD_WAIT_SECONDS", 6, 10)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        if scope["path"] == "/api/explore/image":
            limit = MAX_FILE_BYTES + 32 * 1024
        elif scope["path"] == "/api/explore/asr":
            limit = MAX_ASR_BYTES + 32 * 1024
        elif scope["path"] == "/api/explore/memory":
            # Six UTF-8 photo cards, 12 recent finds and the deduplication
            # ledger (up to 999 IDs of 64 ASCII characters) must round-trip.
            limit = 96 * 1024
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
        if scope["path"] in ("/api/explore/image", "/api/explore/asr"):
            try:
                session = scope["app"].state.sessions.lookup(
                    headers.get(b"authorization", b"").decode("latin-1"), touch=False)
            except HTTPException as exc:
                return await JSONResponse({"detail": exc.detail}, exc.status_code)(scope, receive, send)
            # Protect the upload even before FastAPI reads the buffered body.
            with session.hold():
                try:
                    async with asyncio.timeout(self.upload_wait):
                        await self.uploads.acquire()
                except TimeoutError:
                    busy = JSONResponse({"detail": "上传人数较多，请稍后再试。"}, 429,
                                        headers={"Retry-After": "2"})
                    return await busy(scope, receive, send)
                try:
                    return await self.buffered(scope, receive, send, limit, too_large)
                finally:
                    self.uploads.release()
        return await self.buffered(scope, receive, send, limit, too_large)

    async def buffered(self, scope, receive, send, limit, too_large):
        # Keep single ASGI chunks as-is. With fragmented uploads release the
        # aggregate buffer as soon as the downstream parser receives its bytes.
        buffer = BytesIO()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                # A reload may interrupt the POST before its last chunk.
                # Complete the middleware response without dispatching a partial request.
                return await Response(status_code=499)(scope, receive, send)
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
                await asyncio.sleep(10)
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
    app.state.zhihu_oauth = ZhihuOAuthStore()
    app.state.decoders = asyncio.Semaphore(capacity("POINTATLAS_DECODERS", 3, 4))
    app.state.remote_speech = SpeechSlots(voice_concurrency("POINTATLAS_TTS_CONCURRENCY"))
    app.state.remote_asr = asyncio.Semaphore(voice_concurrency("POINTATLAS_ASR_CONCURRENCY"))
    app.add_middleware(RequestLimits)
    app.add_middleware(PublicCompression)
    budget = RequestBudget()
    started = time.monotonic()
    search_health = SearchHealth()
    moderation_health = ModerationHealth()
    app.include_router(router)
    # 抠图描边跑马灯 demo 的运行时与模型（前端 assets/vendor/marquee、assets/models）。
    # 缺少可选文件时不启动 Worker，保留按识别区域圈选的能力。
    # 知乎圆桌答主头像套图（前端 assets/expert-avatars）：manifest + 各套 PNG。
    # 目录存在才挂出来：没放套图时页面照常工作，头像列自动退回首字纯色圆。
    for name in ("vendor/marquee", "models", "expert-avatars"):
        directory = FRONTEND / "assets" / name
        if directory.is_dir():
            app.mount("/assets/" + name, StaticFiles(directory=str(directory)),
                      name="marquee-" + name.replace("/", "-"))
    # Vue 新主页构建产物（frontend/home/）：存在时挂在 /home/，与探索页同源共享会话与 localStorage
    home_dir = FRONTEND / "home"
    if home_dir.is_dir():
        app.mount("/home", StaticFiles(directory=str(home_dir), html=True), name="home")

    @app.get("/api/explore/health")
    async def health():
        search, moderation = await asyncio.gather(search_health.check(), moderation_health.check())
        return {"app": "ok", **vision_health(), **search, **moderation,
                "uptime": int(time.monotonic() - started)}

    @app.get("/api/version")
    def home_version():
        """Only expose public build metadata, even when the home bundle is missing."""
        try:
            info = json.loads((home_dir / "version.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
        if not isinstance(info, dict):
            info = {}
        commit = info.get("commit")
        built = info.get("build_time")
        return {
            "commit": commit if isinstance(commit, str) and re.fullmatch(r"[a-f0-9]{7,40}", commit) else "unknown",
            "build_time": built if isinstance(built, str) and re.fullmatch(
                r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", built) else None,
            "dirty": info.get("dirty") if isinstance(info.get("dirty"), bool) else None,
        }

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
        begin = time.monotonic()
        wait = budget.retry_after(request, app.state.sessions)
        if wait:
            response = JSONResponse({"detail": "请求有点多，请稍后再试。"}, 429,
                                    headers={"Retry-After": str(wait)})
        else:
            response = await call_next(request)
        response_policy(request, response)
        # Log the fixed route template, never the URL, query, headers or body.
        path = getattr(request.scope.get("route"), "path", "")
        if path.startswith("/api/") and response.status_code >= 400:
            LOG.info("api_response method=%s route=%s status=%d elapsed_ms=%d",
                     request.method, path, response.status_code, (time.monotonic() - begin) * 1000)
        return response

    def _is_secure_request(request: Request) -> bool:
        return (
            request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"
        )

    async def _complete_oauth_callback(request: Request, code: str, state: str = "") -> RedirectResponse:
        config = load_oauth_config()
        secure = _is_secure_request(request)
        if not config.enabled:
            resp = RedirectResponse("/?oauth_error=unconfigured", status_code=302)
            resp.delete_cookie(PENDING_COOKIE, path="/")
            return resp
        pending = request.cookies.get(PENDING_COOKIE, "")
        if not app.state.zhihu_oauth.consume_pending(pending, state):
            resp = RedirectResponse("/?oauth_error=invalid_state", status_code=302)
            resp.delete_cookie(PENDING_COOKIE, path="/")
            return resp
        try:
            access_token, expires_in = await exchange_code_for_token(config, code)
            user = await fetch_user_profile(access_token)
        except Exception:
            resp = RedirectResponse("/?oauth_error=exchange_failed", status_code=302)
            resp.delete_cookie(PENDING_COOKIE, path="/")
            return resp
        sid = app.state.zhihu_oauth.create_session(access_token, expires_in, user)
        resp = RedirectResponse("/", status_code=302)
        resp.delete_cookie(PENDING_COOKIE, path="/")
        resp.set_cookie(
            SESSION_COOKIE,
            sid,
            max_age=expires_in,
            httponly=True,
            secure=secure,
            samesite="lax",
            path="/",
        )
        return resp

    @app.get("/api/oauth/zhihu/login")
    async def zhihu_oauth_login(request: Request):
        config = load_oauth_config()
        if not config.enabled:
            raise HTTPException(503, "知乎 OAuth 登录尚未在服务端配置。")
        state = app.state.zhihu_oauth.create_pending()
        resp = RedirectResponse(build_authorize_url(config, state=state), status_code=302)
        resp.set_cookie(
            PENDING_COOKIE,
            state,
            max_age=PENDING_TTL_SECONDS,
            httponly=True,
            secure=_is_secure_request(request),
            samesite="lax",
            path="/",
        )
        return resp

    @app.get("/api/oauth/zhihu/callback")
    async def zhihu_oauth_callback(request: Request):
        code = (
            request.query_params.get("authorization_code")
            or request.query_params.get("code")
            or ""
        ).strip()
        if not code:
            return RedirectResponse("/?oauth_error=missing_code", status_code=302)
        state = request.query_params.get("state", "").strip()
        return await _complete_oauth_callback(request, code, state)

    @app.get("/api/oauth/zhihu/me")
    async def zhihu_oauth_me(request: Request):
        config = load_oauth_config()
        if not config.enabled:
            return {"configured": False, "logged_in": False, "user": None, "favorites": []}
        sid = request.cookies.get(SESSION_COOKIE, "")
        entry = app.state.zhihu_oauth.get_session(sid)
        if entry is None:
            return {"configured": True, "logged_in": False, "user": None, "favorites": []}
        store = app.state.zhihu_oauth
        async with entry.favorites_lock:
            if store.get_session(sid) is not entry:
                return {"configured": True, "logged_in": False, "user": None, "favorites": []}
            if store.clock() >= entry.favorites_until:
                entry.favorites = await fetch_user_recent_favorites(config, entry.access_token, limit=3)
                # Never serve stale favorites after an error or revocation.
                entry.favorites_until = store.clock() + (300 if entry.favorites else 30)
        if store.get_session(sid) is not entry:
            return {"configured": True, "logged_in": False, "user": None, "favorites": []}
        return {
            "configured": True,
            "logged_in": True,
            "user": dict(entry.user),
            "favorites": entry.favorites,
        }

    @app.post("/api/oauth/zhihu/logout")
    async def zhihu_oauth_logout(request: Request):
        sid = request.cookies.get(SESSION_COOKIE, "")
        app.state.zhihu_oauth.delete_session(sid)
        resp = JSONResponse({"ok": True, "logged_in": False})
        resp.delete_cookie(SESSION_COOKIE, path="/")
        resp.delete_cookie(PENDING_COOKIE, path="/")
        return resp

    # 儿童内容安全规则概览与只读查询（供主页 8 秒模式切换动画读取真实规则与实时判别结果，不生成内容、不暴露完整词表）
    from fastapi import Form
    from backend.agents import content_safety
    from backend.explore_settings import child_age

    @app.get("/api/safety/rules")
    def safety_rules():
        """儿童内容安全规则概览：分类、词表规模、处置动作。"""
        return content_safety.rules_snapshot()

    @app.post("/api/safety/check")
    async def safety_check(text: str = Form(...), stage: str = Form("output"),
                           age: int = Form(child_age())):
        """敏感内容查询：给一段文本，返回分类命中与处置建议（不生成内容）。"""
        if stage not in ("input", "output", "book", "prompt"):
            raise HTTPException(400, "stage 只能是 input/output/book/prompt")
        res = content_safety.check_text(text, stage=stage, age=age)
        data = res.to_dict()
        data["refusal"] = (content_safety.refusal_for(res)
                           if res.action in ("block", "care", "privacy") else "")
        return data

    @app.api_route("/", methods=["GET", "HEAD"])
    async def home_entry(request: Request):
        # 黑客松登记的回调地址为根路径（如 https://60.205.184.168/）：收到 authorization_code / code 时立即完成服务端换票并重定向清理 URL
        oauth_code = (
            request.query_params.get("authorization_code")
            or request.query_params.get("code")
            or ""
        ).strip()
        if oauth_code:
            if request.method == "HEAD":
                return Response(status_code=200)  # 探测请求不能消耗一次性授权码
            return await _complete_oauth_callback(
                request, oauth_code, request.query_params.get("state", "").strip()
            )
        if not (home_dir / "index.html").is_file():
            return await explore_page()  # 兼容未附带 Vue 构建产物的离线包
        query = urlencode([
            (key, value) for key, value in request.query_params.multi_items()
            if key not in {"authorization_code", "code", "state"}
        ])
        return RedirectResponse("/home/" + ("?" + query if query else ""), status_code=302)

    @app.api_route("/explore-page", methods=["GET", "HEAD"])
    async def explore_page():
        # 主页从这个地址加载带运行时配置的探索界面，不能再请求根路径。
        from backend.agents.point_vision import point_name_provider
        from backend.agents.zhida_narrator import qwen_followup_available
        vision_provider = point_name_provider()
        cloud_vision = vision_provider in {"deepseek", "qwen"}
        custom_voice = remote_speech_enabled()
        custom_asr = remote_asr_enabled()
        cloud_followup = qwen_followup_available()
        page = (FRONTEND / "explore.html").read_text(encoding="utf-8")
        # Do not start a worker that imports files missing from a clean clone.
        if not marquee_installed():
            page = page.replace('id="call"', 'id="call" data-segmentation="off"', 1)
        if vision_provider == "deepseek":
            notice = "<p>本页使用 DeepSeek 识图。点选识别或追问画面细节时，会向它发送整图缩略图和局部图，追问时还会发送相应问题。</p>"
            page = page.replace("<!-- vision-provider-notice -->", notice)
        elif vision_provider == "qwen":
            notice = "<p>本页使用阿里云百炼 Qwen 识图。点选识别或追问画面细节时，会向它发送整图缩略图和局部图，追问时还会发送相应问题。</p>"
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
            notices.append("<p>生成讲解、追问回复和互动引导时，选中的知乎片段、经过筛查的提问和近期对话文字可能发送给阿里云百炼。</p>")
        if notices:
            page = page.replace("<!-- speech-provider-notice -->", "\n".join(notices))
        return HTMLResponse(page)

    @app.api_route("/assets/{name}", methods=["GET", "HEAD"])
    async def public_asset(name: str, request: Request):
        if name not in ASSETS or not (FRONTEND / "assets" / name).is_file():
            raise HTTPException(404)
        return await StaticFiles(directory=FRONTEND / "assets").get_response(name, request.scope)

    return app


app = create_app(model_lifespan=local_model)

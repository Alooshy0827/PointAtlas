"""Private, short-lived exploration sessions for the web and camera clients."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import tempfile
import time
from typing import Literal

import httpx

from anyio import CancelScope, create_task_group
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import UploadFile
from starlette.responses import StreamingResponse
from backend.agents.native_cache import FrameVisionCache
from backend.explore_speech import fetch_bailian_speech, read_limited, speech_provider
from backend.explore_timing import PointTiming, timed

router = APIRouter(prefix="/api/explore")
MAX_FILE_BYTES = 8 * 1024 * 1024
SPEECH_PORT = 17860
MAX_SPEECH_CHARS = 360
MAX_SPEECH_BYTES = 3 * 1024 * 1024


def remote_speech_enabled():
    return os.getenv("POINTATLAS_REMOTE_TTS", "").strip().lower() in {"1", "true", "on", "yes"}


async def fetch_remote_speech(text):
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(25, connect=1)) as client:
            async with client.stream(
                "POST", f"http://127.0.0.1:{SPEECH_PORT}/speech", json={"text": text},
                headers={"X-PointAtlas-Speech": "1"},
            ) as source:
                source.raise_for_status()
                if source.headers.get("content-type") != "audio/wav":
                    raise ValueError("invalid audio type")
                parts = await read_limited(source, MAX_SPEECH_BYTES)
                if not parts.startswith(b"RIFF") or parts[8:12] != b"WAVE":
                    raise ValueError("invalid WAV")
                return parts
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "定制语音暂时不可用。") from exc


def stale():
    return HTTPException(409, "画面或指认已更新，请重新指一处。")


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(gt=0, le=2**53 - 1)
    selection: int = Field(gt=0, le=2**53 - 1)


class Point(Selection):
    x: float = Field(ge=0, le=1, allow_inf_nan=False)
    y: float = Field(ge=0, le=1, allow_inf_nan=False)
    request_id: str = Field(min_length=1, max_length=128)
    question: str = Field(default="", max_length=200)
    interaction: Literal["confirm", "direct"] = "confirm"
    rename: bool = False


@dataclass
class Frame:
    data: bytes
    width: int
    height: int
    digest: bytes
    native_cache: FrameVisionCache = field(default_factory=FrameVisionCache)
    labels: dict[tuple[int, int], dict] = field(default_factory=dict)


def prepare_frame(data: bytes, previous: Frame | None = None) -> Frame:
    """Keep points aligned with browser orientation and discard private metadata."""
    if not data or len(data) > MAX_FILE_BYTES:
        raise HTTPException(413 if data else 422, "请选择 8 MB 以内的图片。")
    digest = sha256(data).digest()
    if previous is not None and digest == previous.digest:
        return previous
    try:
        with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
            if image.width * image.height > 16_000_000 or image.width < 2 or image.height < 2:
                raise HTTPException(422, "图片尺寸不合适，请缩小或重拍。")
            ImageOps.exif_transpose(image, in_place=True)
            image.thumbnail((2048, 2048))
            if image.has_transparency_data:
                rgba = image if image.mode == "RGBA" else image.convert("RGBA")
                image = Image.new("RGB", rgba.size, "white")
                image.paste(rgba, mask=rgba.getchannel("A"))
            elif image.mode != "RGB":
                image = image.convert("RGB")
            image.info.clear()
            output = BytesIO()
            image.save(output, "JPEG", quality=88, exif=b"", icc_profile=None)
            return Frame(output.getvalue(), image.width, image.height, digest)
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise HTTPException(422, "图片无法读取，请选择 JPEG、PNG 或 WebP。") from exc


async def inspect_detail(*args, **kwargs):
    from backend.agents.object_detail import inspect_detail as inspect
    return await inspect(*args, **kwargs)


async def explain_detail(*args, **kwargs):
    from backend.agents.explanation import explain_detail as explain
    return await explain(*args, **kwargs)


async def analyze_frame_scene(frame: Frame):
    from backend.agents.object_detail import analyze_scene
    with tempfile.TemporaryDirectory(prefix="pointatlas-scene-") as directory:
        path = Path(directory) / "frame.jpg"
        path.write_bytes(frame.data)
        return await analyze_scene(str(path), frame.native_cache)


class PointRun:
    """Concurrent retries share the worker and its short sequence of progress events."""

    def __init__(self, session, point, previous, answer):
        self.events = []
        self.changed = asyncio.Event()
        self.terminal = asyncio.Event()
        self.readers = 0
        self.streamed = False
        self.interrupted = False
        self.timing = PointTiming(session.local_slot, self.progress)
        with self.timing.activate():
            self.task = asyncio.create_task(resolve(session, point, previous, answer, self))
        session.workers.add(self.task)
        self.task.add_done_callback(session.workers.discard)
        self.task.add_done_callback(self.finished)

    async def progress(self, event, data):
        self.check_current()
        self.timing.mark(event)
        self.events.append((event, data))
        self.changed.set()

    def finished(self, task):
        if not task.cancelled():
            task.exception()  # An interrupted worker can finish after its last reader leaves.
        self.changed.set()
        self.terminal.set()
        self.timing.report(task, self.interrupted)

    def cancel(self):
        self.interrupted = True
        self.events.clear()
        self.task.cancel()
        self.changed.set()
        self.terminal.set()

    def check_current(self):
        if self.interrupted:
            raise stale()

    async def result(self):
        # Native cleanup may continue after a stop. Wake remaining JSON readers
        # as soon as this selection is invalidated, just like streaming readers.
        await self.terminal.wait()
        self.check_current()
        try:
            return self.task.result()
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, "探索服务暂时未响应，请再试一次。") from exc

    @asynccontextmanager
    async def reader(self, session, *, stream=False):
        self.readers += 1
        if stream:
            self.streamed = True
        try:
            yield
        finally:
            self.readers -= 1
            # Preserve detached JSON-only retries. Once streaming, keep working
            # only while another JSON or SSE client still needs this selection.
            if self.streamed and not self.readers and not self.interrupted and not self.task.done():
                session.run = None
                self.cancel()
                with CancelScope(shield=True):
                    await asyncio.gather(self.task, return_exceptions=True)


@dataclass
class Session:
    touched: float = field(default_factory=time.monotonic)
    version: int = 0
    selection: int = 0
    frame: Frame | None = None
    operation: Point | None = None
    run: PointRun | None = None
    point: tuple[float, float] | None = None
    detail: dict | None = None
    explanation: dict | None = None
    first_tellings: dict[tuple[str, str], dict] = field(default_factory=dict)
    workers: set[asyncio.Task] = field(default_factory=set, repr=False)
    local_slot: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(1), repr=False)
    scene_task: asyncio.Task | None = field(default=None, repr=False)

    def interrupt(self):
        if self.run is not None:
            self.run.cancel()
        self.run = None
        self.operation = None

    def cancel_scene(self):
        if self.scene_task is not None and not self.scene_task.done():
            self.scene_task.cancel()
        self.scene_task = None

    def warm_scene(self, frame: Frame):
        """Pre-analyze the uploaded whole image locally in the background before the first click."""
        self.cancel_scene()
        from backend.agents import point_vision
        # Cloud vision must never leave the server on bare upload before the user taps a detail.
        if (frame.native_cache.scene_ready
                or point_vision.point_name_provider() != "local"
                or not point_vision.available()):
            return

        async def _noop(event, data):
            pass

        async def run_warm():
            try:
                await analyze_frame_scene(frame)
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

        with PointTiming(self.local_slot, _noop).activate():
            task = asyncio.create_task(run_warm())
        self.scene_task = task
        self.workers.add(task)
        task.add_done_callback(self.workers.discard)

    def forget_detail(self):
        self.detail = self.point = self.explanation = None


class Sessions:
    def __init__(self, clock=time.monotonic, ttl=20 * 60, limit=48):
        self.clock = clock
        self.ttl = ttl
        self.limit = limit
        self.entries: dict[str, Session] = {}
        # Workers can outlive the selection or session while native cleanup runs.
        self.workers: set[asyncio.Task] = set()
        self.local_slot = asyncio.Semaphore(1)

    def expire(self):
        cutoff = self.clock() - self.ttl
        for key, session in list(self.entries.items()):
            if session.touched <= cutoff:
                dropped = self.entries.pop(key)
                dropped.cancel_scene()
                dropped.interrupt()

    def create(self):
        self.expire()
        if len(self.entries) >= self.limit:
            raise HTTPException(429, "体验人数较多，请稍后再试。")
        token = secrets.token_urlsafe(32)
        self.entries[token] = Session(touched=self.clock(), workers=self.workers, local_slot=self.local_slot)
        return token

    def lookup(self, auth: str):
        self.expire()
        scheme, _, token = auth.partition(" ")
        session = self.entries.get(token) if scheme.lower() == "bearer" else None
        if session is None:
            raise HTTPException(401, "请重新开始探索。")
        session.touched = self.clock()
        return session

    def close(self):
        for session in self.entries.values():
            session.cancel_scene()
            session.interrupt()
        self.entries.clear()


async def current_session(request: Request, authorization: str = Header(default="")):
    return request.app.state.sessions.lookup(authorization)


@router.post("/session")
async def create_session(request: Request):
    return {"token": request.app.state.sessions.create(), "version": 0}


@router.post("/image")
async def upload_image(request: Request, session: Session = Depends(current_session)):
    async with request.form(max_files=1, max_fields=1) as form:
        file = form.get("file")
        try:
            version = int(form["version"])
            if not 0 < version < 2**53:
                raise ValueError
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(422, "画面版本无效。") from exc
        if version < session.version:
            raise stale()
        if not isinstance(file, UploadFile):
            raise HTTPException(422, "请上传图片。")
        raw = await file.read(MAX_FILE_BYTES + 1)
    decoders = request.app.state.decoders
    await decoders.acquire()
    previous = session.frame if version == session.version else None
    worker = asyncio.create_task(asyncio.to_thread(prepare_frame, raw, previous))

    def decoded(task):
        # A disconnected request cannot stop an in-flight Pillow thread. Return
        # capacity only when that thread actually finishes.
        decoders.release()
        if not task.cancelled():
            task.exception()

    worker.add_done_callback(decoded)
    frame = await asyncio.shield(worker)
    if version < session.version:
        raise stale()
    if version == session.version:
        if session.frame is None or frame.digest != session.frame.digest:
            raise stale()
    else:
        session.interrupt()
        session.cancel_scene()
        session.forget_detail()
        session.first_tellings.clear()
        session.frame, session.version, session.selection = frame, version, 0
        session.warm_scene(frame)
    return {"version": version, "width": frame.width, "height": frame.height}


async def get_detail(frame: Frame, point: Point, hint: str):
    # Use a server-generated path; the model needs a local file only during recognition.
    with tempfile.TemporaryDirectory(prefix="pointatlas-detail-") as directory:
        path = Path(directory) / "frame.jpg"
        path.write_bytes(frame.data)
        # The native reader handles cancellation while it owns this file. Once
        # the crop is in memory, stale model requests should stop immediately.
        if point.interaction == "direct":
            return await inspect_detail(str(path), point.x, point.y, hint, direct=True,
                                        native_cache=frame.native_cache)
        return await inspect_detail(str(path), point.x, point.y, hint)


async def resolve(session: Session, point: Point, previous: dict | None, prior_answer: dict | None,
                  run: PointRun):
    question = point.question.strip()
    frame = session.frame
    pixel = round(point.x * (frame.width - 1)), round(point.y * (frame.height - 1))
    if point.rename:
        # A correction starts a new topic even at the same pixel. The prior
        # answer belongs to the old label and cannot ground the next question.
        previous = prior_answer = None
    if previous and question and previous["status"] == "recognized":
        detail = dict(previous)
        if prior_answer:
            detail["previous_explanation"] = prior_answer
    elif previous and question and question in previous.get("candidates", []):
        context = previous.get("candidate_objects", {}).get(question, previous.get("object", ""))
        detail = {**previous, "status": "recognized", "label": question, "object": context, "confirmed": True}
        question = ""
    else:
        hint = question if point.rename or (previous and previous["status"] != "recognized") else ""
        detail = frame.labels.get(pixel) if point.interaction == "direct" and not hint else None
        if detail is None:
            await run.progress("stage", {"stage": "vision"})
            with timed("vision"):
                if session.scene_task is not None and not session.scene_task.done() and not frame.native_cache.scene_ready:
                    try:
                        await asyncio.shield(session.scene_task)
                    except Exception:
                        pass
                detail = await get_detail(frame, point, hint)
        if hint:
            question = ""
            if detail.get("method") != "child_confirmed" or detail["status"] != "recognized":
                detail = {**detail, "status": "unclear", "label": "", "candidates": [],
                          "prompt": "可以填一个物品或部位的名字，也可以再指一处。"}
        elif point.interaction == "direct":
            if detail["status"] == "needs_confirmation":
                detail = {**detail, "status": "unclear", "label": "", "candidates": [],
                          "prompt": "这一小块我还没认出来。可以再指一处，或告诉我它叫什么。"}
        elif detail["status"] == "recognized":
            label = detail["label"]
            detail = {**detail, "status": "needs_confirmation", "candidates": [label],
                      "prompt": f"你想了解的是{label}吗？"}
    status = detail["status"]
    result = {
        "version": point.version, "selection": point.selection,
        "detail": detail.get("label", ""), "region": detail.get("bbox"),
        "mode": "observation", "narration": "none", "sources": [], "options": [], "query": "",
    }
    explanation = None
    matched = False
    if status == "recognized":
        await run.progress("recognized", {"detail": result["detail"], "region": result["region"]})
        key = (detail.get("object", ""), detail["label"])
        explanation = session.first_tellings.get(key) if not question else None
        if explanation is None:
            explanation = await explain_detail(detail, question, on_progress=run.progress)
        source = explanation.get("source")
        matched = explanation["status"] == "matched" and source is not None
        result.update(status="ok" if matched else (
            "unavailable" if explanation["status"] == "unavailable" else "no_match"),
            text=explanation["text"], mode=explanation["kind"], narration=explanation.get("narration", "none"),
            sources=[source] if matched else [], query=explanation.get("query", ""))
    else:
        result.update(status="clarify" if status == "needs_confirmation" else "unclear",
                      options=detail.get("candidates", []),
                      text=detail.get("prompt") or "可以告诉我你指的细节叫什么吗？")
    run.check_current()
    if point.interaction == "direct" and not question and status == "recognized":
        if pixel not in frame.labels and len(frame.labels) >= 64:
            del frame.labels[next(iter(frame.labels))]
        frame.labels[pixel] = detail
    session.point = (point.x, point.y)
    session.detail = {k: v for k, v in detail.items() if k != "previous_explanation"}
    # Keep the last grounded narration after an outage, an unanswerable question,
    # or a request to see the source. Later questions can still refer to that turn.
    session.explanation = prior_answer
    if matched and result["narration"] != "attribution":
        repeating_excerpt = (result["narration"] == "excerpt" and prior_answer
                             and explanation["source"] == prior_answer["source"])
        if not repeating_excerpt:
            session.explanation = explanation
        if not question and result["narration"] == "zhida":
            if key not in session.first_tellings and len(session.first_tellings) >= 32:
                del session.first_tellings[next(iter(session.first_tellings))]
            session.first_tellings[key] = explanation
    return result


def start_point(point: Point, session: Session) -> PointRun:
    if point.rename and (point.interaction != "direct" or not point.question.strip()):
        raise HTTPException(422, "请输入要改成的物品或部位名称。")
    if point.version != session.version or session.frame is None or point.selection < session.selection:
        raise stale()
    if point.selection == session.selection:
        if point != session.operation:
            raise stale()
        if session.run is not None:
            return session.run
        # All stream readers disconnected. An identical retry can restart the work.
    same_detail = session.point == (point.x, point.y) and bool(point.question.strip())
    if point.interaction == "direct" and point.question.strip() and not point.rename and not same_detail:
        raise stale()
    previous = session.detail if same_detail else None
    answer = session.explanation if same_detail else None
    session.interrupt()
    if not same_detail:
        session.forget_detail()
    session.selection = point.selection
    session.operation = point
    session.run = PointRun(session, point, previous, answer)
    return session.run


@router.post("/point")
async def submit_point(point: Point, response: Response, session: Session = Depends(current_session)):
    run = start_point(point, session)
    trace_header = {"X-PointAtlas-Trace": run.timing.trace}
    response.headers.update(trace_header)
    async with run.reader(session):
        try:
            return await run.result()
        except HTTPException as exc:
            # FastAPI constructs a new response for an exception.
            raise HTTPException(exc.status_code, exc.detail, headers={**(exc.headers or {}), **trace_header}) from exc


def sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def point_events(run: PointRun, cached: bool):
    cursor = 0
    try:
        while not run.interrupted:
            if cursor < len(run.events):
                event, data = run.events[cursor]
                cursor += 1
                if not cached or event == "recognized":
                    yield sse(event, data)
            elif run.task.done():
                break
            else:
                run.changed.clear()
                await run.changed.wait()
        result = await run.result()
        yield sse("result", result)
    except HTTPException as exc:
        yield sse("error", {"status": exc.status_code, "detail": exc.detail})


class PointStream(StreamingResponse):
    def __init__(self, session, run):
        self.session = session
        self.run = run
        super().__init__(point_events(run, cached=run.task.done()),
                         media_type="text/event-stream",
                         headers={"X-Accel-Buffering": "no", "X-PointAtlas-Trace": run.timing.trace})

    async def __call__(self, scope, receive, send):
        async with self.run.reader(self.session, stream=True):
            # Watch receive even on ASGI 2.4+, where a blocked provider may leave
            # no outgoing writes on which to detect a disconnect.
            async with create_task_group() as group:
                async def watch_disconnect():
                    await self.listen_for_disconnect(receive)
                    group.cancel_scope.cancel()

                group.start_soon(watch_disconnect)
                try:
                    await self.stream_response(send)
                except OSError:
                    pass  # ASGI send on a closed connection.
                finally:
                    group.cancel_scope.cancel()
                    await self.body_iterator.aclose()


@router.post("/point/stream")
async def stream_point(point: Point, session: Session = Depends(current_session)):
    return PointStream(session, start_point(point, session))


@router.post("/speech")
async def speak_answer(selection: Selection, request: Request, session: Session = Depends(current_session)):
    if not remote_speech_enabled():
        raise HTTPException(404)
    run = session.run
    if (selection.version != session.version or selection.selection != session.selection
            or run is None or not run.terminal.is_set()):
        raise stale()
    answer = await run.result()
    text = answer["text"].strip()
    if answer["status"] != "ok" or not 0 < len(text) <= MAX_SPEECH_CHARS:
        raise HTTPException(422, "这段讲述可用浏览器朗读。")
    gate = request.app.state.remote_speech
    if gate.locked():
        raise HTTPException(429, "定制语音正在为其他访客生成。")
    provider = speech_provider()
    async with gate:
        if provider == "loopback":
            wav = await fetch_remote_speech(text)
        elif provider == "bailian":
            try:
                wav = await fetch_bailian_speech(text, MAX_SPEECH_BYTES)
            except (httpx.HTTPError, TimeoutError, ValueError):
                raise HTTPException(503, "定制语音暂时不可用。") from None
        else:
            raise HTTPException(503, "定制语音暂时不可用。")
    if session.run is not run:
        raise stale()
    return Response(wav, media_type="audio/wav")


@router.post("/stop")
async def stop(selection: Selection, session: Session = Depends(current_session)):
    if selection.version != session.version or selection.selection < session.selection:
        raise stale()
    if selection.selection == session.selection and session.operation is not None:
        raise stale()
    session.interrupt()
    session.selection = selection.selection
    return {"ok": True}
